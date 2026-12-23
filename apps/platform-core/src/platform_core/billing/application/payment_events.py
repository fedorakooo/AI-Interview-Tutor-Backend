"""The only place where a payment changes a plan or a pack."""

import logging
from collections.abc import Mapping
from uuid import UUID

from platform_core.billing.application.interfaces import IBillingUnitOfWork
from platform_core.billing.application.packs import save_pack
from platform_core.billing.application.payments import PaymentTools
from platform_core.billing.application.plan_assignment import change_subscription, lock_workspace
from platform_core.billing.domain.payments import (
    DisputeStatus,
    PaidSubscription,
    PaymentDispute,
    PaymentEvent,
    PaymentIssue,
    PaymentIssueKind,
    ProviderSubscription,
    choose_subscription,
)
from platform_core.billing.domain.plans import Plan
from platform_core.workspaces.public import Workspace, WorkspaceKind, WorkspaceNotFoundError

logger = logging.getLogger(__name__)


class HandlePaymentEvent:
    """Processes a verified message of the provider once.

    A message only tells which object has changed. The state is read from the provider under the lock of the payments
    of the workspace, so messages that are late, repeated or reversed all end in the current state. When something
    fails, the event is not marked as processed, and the provider sends it again.
    """

    def __init__(self, tools: PaymentTools) -> None:
        self._tools = tools

    async def __call__(self, body: bytes, headers: Mapping[str, str]) -> None:
        provider = self._tools.get_provider()
        event = provider.read_event(body, headers)
        async with self._tools.unit_of_work() as uow:
            if await uow.payments.is_processed(event.id):
                return
            known = await uow.payments.get(event.subscription_id) if event.subscription_id else None
        workspace_id = known.workspace_id if known else await self._find_workspace(event)
        if workspace_id is None:
            async with self._tools.unit_of_work() as uow:
                await uow.payments.add_event(event)
            return

        async with self._tools.lock.hold(workspace_id) as unit_of_work:
            async with unit_of_work() as uow:
                if await uow.payments.is_processed(event.id):
                    return
            subscription = await provider.get_subscription(event.subscription_id) if event.subscription_id else None
            pack_payment = await provider.get_pack_payment(event.payment_id) if event.payment_id else None
            dispute = await provider.get_dispute(event.dispute_id) if event.dispute_id else None
            async with unit_of_work() as uow:
                await uow.payments.add_event(event)
                if subscription is not None:
                    await save_subscription(subscription, workspace_id, self._tools, uow)
                if pack_payment is not None:
                    await save_pack(pack_payment, self._tools, uow)
                    if event.checkout_id:
                        # The page has done its work, and it cannot be paid again.
                        await uow.payments.delete_checkout(event.checkout_id)
                if dispute is not None:
                    await self._save_dispute(dispute, workspace_id, uow, is_for_pack=pack_payment is not None)

    async def _find_workspace(self, event: PaymentEvent) -> UUID | None:
        """Return None for the objects that Core did not create."""
        provider = self._tools.get_provider()
        if event.subscription_id:
            subscription = await provider.get_subscription(event.subscription_id)
            return subscription.workspace_id if subscription else None
        if event.payment_id:
            payment = await provider.get_pack_payment(event.payment_id)
            if payment:
                return payment.workspace_id
        if event.dispute_id:
            dispute = await provider.get_dispute(event.dispute_id)
            if dispute and dispute.customer_id:
                async with self._tools.unit_of_work() as uow:
                    return await uow.payments.find_workspace(dispute.customer_id)
        return None

    async def _save_dispute(
        self, dispute: PaymentDispute, workspace_id: UUID, uow: IBillingUnitOfWork, *, is_for_pack: bool
    ) -> None:
        """A plan stays during a dispute, and a pack loses the disputed part together with its payment."""
        kind, now = PaymentIssueKind.PAYMENT_DISPUTE, self._tools.clock()
        if dispute.status == DisputeStatus.CLOSED:
            await uow.payment_issues.resolve_fixed(kind, [dispute.id], now)
            return
        details = {
            "status": dispute.status,
            "payment_id": dispute.payment_id,
            "amount": dispute.amount,
            "paid_for": "pack" if is_for_pack else "plan",
        }
        last = await uow.payment_issues.find_last(kind, dispute.id)
        if last is None or last.details != details:
            # The provider sends several messages about one state, and somebody may have resolved the issue already.
            await _report(uow, PaymentIssue(kind, dispute.id, workspace_id, details, now))


async def save_subscription(
    found: ProviderSubscription, workspace_id: UUID, tools: PaymentTools, uow: IBillingUnitOfWork
) -> None:
    """Follow this state of the subscription, which was read under the lock of the payments."""
    workspace = await _lock_if_open(workspace_id, uow)
    now = tools.clock()
    known = await uow.payments.get(found.id)
    plan = found.plan or (known.plan if known else None)
    if plan not in (Plan.PRO, Plan.TEAM):
        await _report(uow, PaymentIssue(PaymentIssueKind.UNKNOWN_PLAN, found.id, workspace_id, {}, now))
        return
    paid = PaidSubscription.copy(found, workspace_id, plan, known, now)
    await uow.payments.save(paid)
    if workspace is not None:
        await _change_plan(workspace, tools, uow)
    elif paid.was_paid and not (known and known.was_paid):
        # The page was open when the workspace was closed. The payments stop by themselves, but the money stays.
        details = {"plan": paid.plan, "seats": paid.seats}
        issue = PaymentIssue(PaymentIssueKind.SUBSCRIPTION_WITHOUT_WORKSPACE, paid.id, workspace_id, details, now)
        await _report(uow, issue)


async def _change_plan(workspace: Workspace, tools: PaymentTools, uow: IBillingUnitOfWork) -> None:
    now, is_organization = tools.clock(), workspace.kind == WorkspaceKind.ORGANIZATION
    every = await uow.payments.find_by_workspace(workspace.id)
    live: list[str] = [item.id for item in every if item.is_live]
    if len(live) > 1:
        details = {"subscription_ids": live}
        issue = PaymentIssue(PaymentIssueKind.DUPLICATE_SUBSCRIPTION, live[0], workspace.id, details, now)
        await _report(uow, issue)

    subscription = await uow.subscriptions.get(workspace.id)
    chosen = choose_subscription(every, subscription.paid_subscription_id, subscription.period_start)
    if chosen is None:
        return
    problem = None
    if chosen.plan.is_for_organizations != is_organization:
        problem = PaymentIssueKind.WRONG_PLAN
    elif subscription.is_given_by_hand(now):
        problem = PaymentIssueKind.MANUAL_PLAN_CONFLICT
    if problem:
        if chosen.is_live:
            await _report(uow, PaymentIssue(problem, chosen.id, workspace.id, {"plan": chosen.plan}, now))
        return
    await change_subscription(
        uow,
        workspace,
        lambda current: current.follow_payment(chosen, tools.limits, is_organization=is_organization),
        tools.limits,
        action="billing.plan_paid",
        # The provider is not a person, so the record names the owner, like the other automatic changes.
        actor_user_id=workspace.owner_user_id,
        now=now,
    )


async def _lock_if_open(workspace_id: UUID, uow: IBillingUnitOfWork) -> Workspace | None:
    try:
        return await lock_workspace(workspace_id, uow)
    except WorkspaceNotFoundError:
        return None


async def _report(uow: IBillingUnitOfWork, issue: PaymentIssue) -> None:
    logger.error("Payment issue kind=%s external_id=%s", issue.kind, issue.external_id)
    await uow.payment_issues.report(issue)
