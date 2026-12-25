"""The purchase of interview packs, and the payments that give them and take them back."""

import logging
from typing import Any
from uuid import UUID

from platform_core.billing.application.interfaces import IBillingUnitOfWork
from platform_core.billing.application.payments import PaymentTools, check_payer, save_checkout
from platform_core.billing.application.plan_assignment import lock_workspace
from platform_core.billing.application.subscriptions import read_subscription
from platform_core.billing.domain.errors import PaymentsUnavailableError, PlanRequiredError
from platform_core.billing.domain.packs import InterviewPack, PackPayment
from platform_core.billing.domain.payments import (
    CheckoutKind,
    PaymentCheckout,
    PaymentCustomer,
    PaymentIssue,
    PaymentIssueKind,
)
from platform_core.workspaces.public import Permission, WorkspaceNotFoundError, require_access

logger = logging.getLogger(__name__)


class StartPackCheckout:
    """Opens the payment page of a pack. A pack adds to a plan, so a workspace without a plan cannot buy it."""

    def __init__(self, tools: PaymentTools) -> None:
        self._tools = tools

    async def __call__(self, workspace_id: UUID, user_id: UUID, code: str) -> str:
        await check_payer(workspace_id, user_id, self._tools)
        provider = self._tools.get_provider()
        offer = self._tools.packs.get(code)
        if offer is None:
            raise PaymentsUnavailableError()
        async with self._tools.lock.hold(workspace_id) as unit_of_work:
            async with unit_of_work() as uow:
                await require_access(workspace_id, user_id, Permission.MANAGE_PAYMENTS, uow)
                subscription = await read_subscription(workspace_id, uow, self._tools.limits)
                if not subscription.is_in_force(self._tools.clock()):
                    raise PlanRequiredError()
                customer = await uow.payments.get_customer(workspace_id)
            if customer is None:
                customer = PaymentCustomer(workspace_id, await provider.create_customer(workspace_id))
            checkout = await provider.open_pack_checkout(customer.customer_id, workspace_id, offer)
            opened = PaymentCheckout(checkout.id, workspace_id, CheckoutKind.PACK, self._tools.clock())
            await save_checkout(customer, opened, user_id, provider, unit_of_work)
        return checkout.url


async def save_pack(payment: PackPayment, tools: PaymentTools, uow: IBillingUnitOfWork) -> None:
    """Bring the pack to this state of its payment, which was read under the lock of the payments.

    A pack appears once for a payment, already without the interviews that were refunded.
    """
    if not payment.is_paid:
        return
    is_open = await _lock_if_open(payment.workspace_id, uow)
    pack = await uow.packs.get_by_payment(payment.id, for_update=True)
    if pack is None:
        if is_open:
            pack = InterviewPack.buy(payment)
            pack.refunded = payment.refunded_interviews
            await uow.packs.add(pack)
        elif payment.refunded_amount < payment.amount:
            # The workspace was closed while its page of the payment was open, so the money has to be returned.
            await _report(PaymentIssueKind.PACK_WITHOUT_WORKSPACE, payment, {}, tools, uow)
        return
    grew = payment.refunded_interviews > pack.refunded
    pack.refunded = payment.refunded_interviews
    await uow.packs.save_refunded(pack)
    if grew and pack.shortfall:
        details = {"pack_id": str(pack.id), "interviews": pack.shortfall}
        await _report(PaymentIssueKind.PACK_REFUND_SHORTFALL, payment, details, tools, uow)


async def _lock_if_open(workspace_id: UUID, uow: IBillingUnitOfWork) -> bool:
    try:
        await lock_workspace(workspace_id, uow)
    except WorkspaceNotFoundError:
        return False
    return True


async def _report(
    kind: PaymentIssueKind, payment: PackPayment, details: dict[str, Any], tools: PaymentTools, uow: IBillingUnitOfWork
) -> None:
    logger.error("Payment issue kind=%s external_id=%s", kind, payment.id)
    await uow.payment_issues.report(PaymentIssue(kind, payment.id, payment.workspace_id, details, tools.clock()))
