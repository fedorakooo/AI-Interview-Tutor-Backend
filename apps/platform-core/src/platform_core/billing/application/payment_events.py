"""The only place where a payment changes a plan or a pack."""

import logging
from collections.abc import Mapping
from uuid import UUID

from platform_core.billing.application.interfaces import IBillingUnitOfWork
from platform_core.billing.application.packs import refresh_pack
from platform_core.billing.application.payments import PaymentTools
from platform_core.billing.application.plan_assignment import change_subscription, lock_workspace
from platform_core.billing.domain.payments import (
    PaidSubscription,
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

    A message only tells which object has changed. The state is read from the provider under the lock of the
    workspace, so messages that are late, repeated or reversed all end in the current state. When something fails,
    the event is not marked as processed, and the provider sends it again.
    """

    def __init__(self, tools: PaymentTools) -> None:
        self._tools = tools

    async def __call__(self, body: bytes, headers: Mapping[str, str]) -> None:
        event = self._tools.get_provider().read_event(body, headers)
        async with self._tools.unit_of_work() as uow:
            if not await uow.payments.add_event(event):
                return
            if event.subscription_id:
                await self._refresh_subscription(event.subscription_id, uow)
            if event.payment_id:
                await refresh_pack(event.payment_id, self._tools, uow)

    async def _refresh_subscription(self, subscription_id: str, uow: IBillingUnitOfWork) -> None:
        provider = self._tools.get_provider()
        known = await uow.payments.get(subscription_id)
        workspace_id = known.workspace_id if known else None
        if workspace_id is None:
            found = await provider.get_subscription(subscription_id)
            workspace_id = found.workspace_id if found else None
        if workspace_id is None:
            logger.info("Ignored a subscription that Core did not create")
            return
        workspace = await _lock_if_open(workspace_id, uow)
        found = await provider.get_subscription(subscription_id)
        if found is None:
            return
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
