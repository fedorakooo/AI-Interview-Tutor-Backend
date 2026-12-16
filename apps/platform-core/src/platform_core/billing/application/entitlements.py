from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from platform_core.billing.application.interfaces import IBillingUnitOfWork
from platform_core.billing.domain.plans import InterviewLimit, PlanLimits
from platform_core.billing.domain.subscription import Subscription
from platform_core.workspaces.public import Permission, count_seats, get_personal_workspace, require_access


@dataclass(frozen=True)
class Entitlements:
    subscription: Subscription
    is_in_force: bool
    interviews: InterviewLimit
    seats_taken: int


class GetEntitlements:
    def __init__(self, unit_of_work: Callable[[], IBillingUnitOfWork], limits: PlanLimits) -> None:
        self._unit_of_work = unit_of_work
        self._limits = limits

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
        now = datetime.now(UTC)
        subscription = await uow.subscriptions.get(workspace_id)
        return Entitlements(
            subscription,
            subscription.is_in_force(now),
            subscription.interview_limit(self._limits, now),
            await count_seats(workspace_id, uow),
        )
