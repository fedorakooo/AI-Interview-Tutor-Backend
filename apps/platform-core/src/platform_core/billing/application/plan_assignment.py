"""How a plan changes. The platform team gives one, for example after a paid invoice, or the customer pays online."""

from collections.abc import Callable
from datetime import datetime
from typing import Any
from uuid import UUID

from platform_core.billing.application.interfaces import IBillingUnitOfWork
from platform_core.billing.application.payments import PaymentTools, check_not_paid_online, close_plan_checkout
from platform_core.billing.domain.plans import Plan, PlanLimits
from platform_core.billing.domain.subscription import PlanTerms, Subscription, check_plan_is_available
from platform_core.identity.public import get_account
from platform_core.workspaces.public import Workspace, WorkspaceKind, count_seats, get_open_workspace


class AssignPlan:
    def __init__(self, tools: PaymentTools) -> None:
        self._tools = tools

    async def __call__(self, workspace_id: UUID, plan: Plan, terms: PlanTerms, *, actor_user_id: UUID) -> Subscription:
        async with self._tools.lock.hold(workspace_id) as unit_of_work:
            await stop_checkout(workspace_id, self._tools, unit_of_work)
            async with unit_of_work() as uow:
                workspace = await lock_workspace(workspace_id, uow)
                return await assign_plan(
                    uow,
                    workspace,
                    plan,
                    terms,
                    self._tools.limits,
                    actor_user_id=actor_user_id,
                    now=self._tools.clock(),
                )


async def stop_checkout(
    workspace_id: UUID, tools: PaymentTools, unit_of_work: Callable[[], IBillingUnitOfWork]
) -> None:
    """Before the platform team gives a plan, the customer must not be able to pay for another one."""
    async with unit_of_work() as uow:
        await check_not_paid_online(workspace_id, uow)
    if tools.provider is not None:
        await close_plan_checkout(workspace_id, tools.provider, unit_of_work)


async def lock_workspace(workspace_id: UUID, uow: IBillingUnitOfWork) -> Workspace:
    """Stop the invitations and the other changes of the seats until the end of the transaction."""
    workspace = await get_open_workspace(workspace_id, uow)
    if workspace.kind == WorkspaceKind.PERSONAL:
        # The copy writes the account, and an account is always locked before its workspace.
        await get_account(workspace.owner_user_id, uow, for_update=True)
    return await get_open_workspace(workspace_id, uow, for_update=True)


async def assign_plan(
    uow: IBillingUnitOfWork,
    workspace: Workspace,
    plan: Plan,
    terms: PlanTerms,
    limits: PlanLimits,
    *,
    actor_user_id: UUID,
    now: datetime,
) -> Subscription:
    """The caller has called ``stop_checkout`` and holds the lock of the workspace."""
    check_plan_is_available(plan, is_organization=workspace.kind == WorkspaceKind.ORGANIZATION)
    # The next message of the provider would undo the change, and the customer would pay twice.
    await check_not_paid_online(workspace.id, uow)
    seats_taken = await count_seats(workspace.id, uow)
    return await change_subscription(
        uow,
        workspace,
        lambda subscription: subscription.assign(plan, terms, limits, seats_taken=seats_taken, now=now),
        limits,
        action="billing.plan_assigned",
        actor_user_id=actor_user_id,
        now=now,
    )


async def change_subscription(
    uow: IBillingUnitOfWork,
    workspace: Workspace,
    change: Callable[[Subscription], None],
    limits: PlanLimits,
    *,
    action: str,
    actor_user_id: UUID,
    now: datetime,
) -> Subscription:
    """The caller holds the lock of the workspace."""
    subscription = await uow.subscriptions.get(workspace.id)
    before = _describe(subscription)
    # The period keeps the old limit even if nobody has used it yet, so fewer seats count only from the next one.
    await _open_period(uow, subscription, limits, now)
    change(subscription)
    await uow.subscriptions.save(subscription)
    await _open_period(uow, subscription, limits, now)
    await uow.legacy_plans.refresh(workspace, subscription)
    uow.audit.record(
        action,
        actor_user_id=actor_user_id,
        target_type="workspace",
        target_id=workspace.id,
        workspace_id=workspace.id,
        details={"from": before, "to": _describe(subscription)},
    )
    return subscription


async def _open_period(uow: IBillingUnitOfWork, subscription: Subscription, limits: PlanLimits, now: datetime) -> None:
    """The limit of a period only grows, so a seat that is removed and added again in the same period adds nothing."""
    if current := subscription.current_period(limits, now):
        period = await uow.usage_periods.open(current)
        await uow.usage_periods.raise_limit(period.id, current.interview_limit)


def _describe(subscription: Subscription) -> dict[str, Any]:
    end = subscription.period_end
    return {"plan": subscription.plan, "seats": subscription.seats, "period_end": end.isoformat() if end else None}
