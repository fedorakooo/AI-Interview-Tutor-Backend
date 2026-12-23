"""The only place where a payment changes a plan or a pack."""

import logging
from collections.abc import Mapping
from uuid import UUID

from platform_core.billing.application.interfaces import IBillingUnitOfWork
from platform_core.billing.application.packs import save_pack
from platform_core.billing.application.payments import PaymentTools
from platform_core.billing.application.plan_assignment import change_subscription, lock_workspace
from platform_core.billing.domain.payments import (
    PaidSubscription,
    PaymentEvent,
    PaymentIssue,
    PaymentIssueKind,
    ProviderSubscription,
    choose_subscription,
)
from platform_core.billing.domain.plans import Plan
from platform_core.workspaces.public import Workspace, WorkspaceNotFoundError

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
            async with unit_of_work() as uow:
                await uow.payments.add_event(event)
                if subscription is not None:
                    await self._save_subscription(subscription, workspace_id, uow)
                if pack_payment is not None:
                    await save_pack(pack_payment, self._tools, uow)

    async def _find_workspace(self, event: PaymentEvent) -> UUID | None:
        """Return None for the objects that Core did not create."""
        provider = self._tools.get_provider()
        if event.subscription_id:
            subscription = await provider.get_subscription(event.subscription_id)
            return subscription.workspace_id if subscription else None
        if event.payment_id:
            payment = await provider.get_pack_payment(event.payment_id)
            return payment.workspace_id if payment else None
        return None

    async def _save_subscription(
        self, found: ProviderSubscription, workspace_id: UUID, uow: IBillingUnitOfWork
    ) -> None:
        workspace = await _lock_if_open(workspace_id, uow)
        paid = await self._save_copy(found, workspace_id, uow)
        if paid is not None and workspace is not None:
            await self._change_plan(workspace, uow)

    async def _save_copy(
        self, found: ProviderSubscription, workspace_id: UUID, uow: IBillingUnitOfWork
    ) -> PaidSubscription | None:
        now = self._tools.clock()
        known = await uow.payments.get(found.id)
        plan = found.plan or (known.plan if known else None)
        if plan not in (Plan.PRO, Plan.TEAM):
            await _report(uow, PaymentIssue(PaymentIssueKind.UNKNOWN_PLAN, found.id, workspace_id, {}, now))
            return None
        paid = PaidSubscription.copy(found, workspace_id, plan, known, now)
        await uow.payments.save(paid)
        return paid

    async def _change_plan(self, workspace: Workspace, uow: IBillingUnitOfWork) -> None:
        now = self._tools.clock()
        every = await uow.payments.find_by_workspace(workspace.id)
        live = [item.id for item in every if item.is_live]
        if len(live) > 1:
            details = {"subscription_ids": live}
            issue = PaymentIssue(PaymentIssueKind.DUPLICATE_SUBSCRIPTION, live[0], workspace.id, details, now)
            await _report(uow, issue)

        subscription = await uow.subscriptions.get(workspace.id)
        chosen = choose_subscription(every, subscription.paid_subscription_id, subscription.period_start)
        if chosen is None:
            return
        await change_subscription(
            uow,
            workspace,
            lambda current: current.follow_payment(chosen, self._tools.limits),
            self._tools.limits,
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
