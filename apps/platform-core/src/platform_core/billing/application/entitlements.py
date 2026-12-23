from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from platform_core.billing.application.interfaces import IBillingUnitOfWork
from platform_core.billing.domain.packs import InterviewPack
from platform_core.billing.domain.payments import PaidSubscription
from platform_core.billing.domain.plans import Plan, PlanLimits
from platform_core.billing.domain.subscription import Subscription
from platform_core.identity.public import get_account
from platform_core.platform.clock import Clock
from platform_core.workspaces.public import (
    Permission,
    count_seats,
    get_open_workspace,
    get_personal_workspace,
    require_access,
)


@dataclass(frozen=True)
class InterviewAllowance:
    """The interviews of the current period. All numbers are 0 when no plan is in force."""

    limit: int = 0
    used: int = 0
    reserved: int = 0
    is_monthly: bool = False
    renews_at: datetime | None = None
    needs_verified_email: bool = False


@dataclass(frozen=True)
class Entitlements:
    subscription: Subscription
    is_in_force: bool
    interviews: InterviewAllowance
    seats_taken: int
    quiz_limit: int
    quizzes_used: int
    packs: list[InterviewPack]
    paid_subscription: PaidSubscription | None = None


class GetEntitlements:
    def __init__(self, unit_of_work: Callable[[], IBillingUnitOfWork], limits: PlanLimits, clock: Clock) -> None:
        self._unit_of_work = unit_of_work
        self._limits = limits
        self._clock = clock

    async def __call__(self, workspace_id: UUID, user_id: UUID) -> Entitlements:
        async with self._unit_of_work() as uow:
            await require_access(workspace_id, user_id, Permission.VIEW_BILLING, uow)
            return await self._read(workspace_id, uow)

    async def of_personal_workspace(self, user_id: UUID) -> Entitlements:
        """TEMP(step-5.12): the old route does not name a workspace."""
        async with self._unit_of_work() as uow:
            workspace = await get_personal_workspace(user_id, uow)
            return await self._read(workspace.id, uow)

    async def _read(self, workspace_id: UUID, uow: IBillingUnitOfWork) -> Entitlements:
        now = self._clock()
        subscription = await uow.subscriptions.get(workspace_id)
        current = subscription.current_period(self._limits, now)
        period = await uow.usage_periods.find(current) if current else None
        return Entitlements(
            subscription,
            subscription.is_in_force(now),
            await self._read_interviews(subscription, now, uow),
            await count_seats(workspace_id, uow),
            subscription.quiz_limit(self._limits, now),
            await uow.quiz_uses.count(period.id) if period else 0,
            await uow.packs.find_active(workspace_id, now),
            await uow.payments.get(subscription.paid_subscription_id) if subscription.paid_subscription_id else None,
        )

    async def _read_interviews(
        self, subscription: Subscription, now: datetime, uow: IBillingUnitOfWork
    ) -> InterviewAllowance:
        current = subscription.current_period(self._limits, now)
        if current is None:
            return InterviewAllowance()
        # Reading creates nothing, so before the first interview the period is only calculated.
        period = await uow.usage_periods.find(current) or current
        return InterviewAllowance(
            limit=period.interview_limit,
            used=period.used,
            reserved=period.reserved,
            is_monthly=period.ends_at is not None,
            renews_at=subscription.renews_at(period),
            needs_verified_email=period.plan == Plan.TRIAL and not await _has_verified_owner(period.workspace_id, uow),
        )


async def _has_verified_owner(workspace_id: UUID, uow: IBillingUnitOfWork) -> bool:
    workspace = await get_open_workspace(workspace_id, uow)
    owner = await get_account(workspace.owner_user_id, uow)
    return owner is not None and owner.is_email_verified
