"""How the platform team gives a plan to a workspace, for example after a paid invoice."""

from collections.abc import Callable
from datetime import datetime
from typing import Any
from uuid import UUID

from platform_core.billing.application.interfaces import IBillingUnitOfWork
from platform_core.billing.domain.plans import Plan, PlanLimits
from platform_core.billing.domain.subscription import PlanTerms, Subscription, check_plan_is_available
from platform_core.identity.public import get_account
from platform_core.platform.clock import Clock
from platform_core.workspaces.public import Workspace, WorkspaceKind, count_seats, get_open_workspace


class AssignPlan:
    def __init__(self, unit_of_work: Callable[[], IBillingUnitOfWork], limits: PlanLimits, clock: Clock) -> None:
        self._unit_of_work = unit_of_work
        self._limits = limits
        self._clock = clock

    async def __call__(self, workspace_id: UUID, plan: Plan, terms: PlanTerms, *, actor_user_id: UUID) -> Subscription:
        async with self._unit_of_work() as uow:
            workspace = await lock_workspace(workspace_id, uow)
            return await assign_plan(
                uow, workspace, plan, terms, self._limits, actor_user_id=actor_user_id, now=self._clock()
            )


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
    """The caller holds the lock of the workspace."""
    check_plan_is_available(plan, is_organization=workspace.kind == WorkspaceKind.ORGANIZATION)
    subscription = await uow.subscriptions.get(workspace.id)
    before = _describe(subscription)
    seats_taken = await count_seats(workspace.id, uow)
    # The period keeps the old limit even if nobody has used it yet, so fewer seats count only from the next one.
    await _open_period(uow, subscription, limits, now)
    subscription.assign(plan, terms, limits, seats_taken=seats_taken, now=now)
    await uow.subscriptions.save(subscription)
    await _open_period(uow, subscription, limits, now)
    await uow.legacy_plans.refresh(workspace, subscription)
    uow.audit.record(
        "billing.plan_assigned",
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
