from datetime import datetime
from uuid import UUID

from sqlalchemy import ColumnElement, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from platform_core.billing.adapters.models import PlanRequestORM, SubscriptionORM
from platform_core.billing.application.interfaces import EndingPlan, IPlanRequestRepository, ISubscriptionRepository
from platform_core.billing.domain.plan_request import PlanRequest, PlanRequestStatus
from platform_core.billing.domain.plans import Plan
from platform_core.billing.domain.subscription import Subscription


class SubscriptionRepository(ISubscriptionRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, workspace_id: UUID) -> Subscription:
        # After a wait for the lock of the workspace, the session must not show the row that it read before.
        row = await self._session.get_one(SubscriptionORM, workspace_id, populate_existing=True)
        return Subscription(
            workspace_id=row.workspace_id,
            plan=Plan(row.plan) if row.plan else None,
            period_start=row.period_start,
            period_end=row.period_end,
            seats=row.seats,
            interviews_per_seat=row.interviews_per_seat,
            paid_subscription_id=row.paid_subscription_id,
        )

    async def add(self, subscription: Subscription) -> None:
        self._session.add(_fill(SubscriptionORM(workspace_id=subscription.workspace_id), subscription))
        await self._session.flush()

    async def save(self, subscription: Subscription) -> None:
        _fill(await self._session.get_one(SubscriptionORM, subscription.workspace_id), subscription)
        await self._session.flush()

    async def take_ending(self, now: datetime, until: datetime, limit: int) -> list[EndingPlan]:
        # The lock is skipped, not awaited: another process handles the row, or a new plan changes its end.
        ending = (
            select(SubscriptionORM.workspace_id)
            .where(
                SubscriptionORM.plan.in_([plan for plan in Plan if plan.is_for_organizations]),
                SubscriptionORM.period_end > now,
                SubscriptionORM.period_end <= until,
                SubscriptionORM.end_notice_for.is_distinct_from(SubscriptionORM.period_end),
            )
            .order_by(SubscriptionORM.period_end)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        rows = await self._session.execute(
            update(SubscriptionORM)
            .where(SubscriptionORM.workspace_id.in_((await self._session.scalars(ending)).all()))
            .values(end_notice_for=SubscriptionORM.period_end)
            .returning(SubscriptionORM.workspace_id, SubscriptionORM.period_end),
            execution_options={"synchronize_session": False},
        )
        return [EndingPlan(workspace_id, period_end) for workspace_id, period_end in rows]


class PlanRequestRepository(IPlanRequestRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, request_id: UUID) -> PlanRequest | None:
        row = await self._session.get(PlanRequestORM, request_id, populate_existing=True)
        return _to_request(row) if row else None

    async def get_open(self, workspace_id: UUID, plan: Plan) -> PlanRequest | None:
        row = await self._session.scalar(
            select(PlanRequestORM).where(
                PlanRequestORM.workspace_id == workspace_id,
                PlanRequestORM.requested_plan == plan,
                PlanRequestORM.status == PlanRequestStatus.OPEN,
            )
        )
        return _to_request(row) if row else None

    async def find(self, status: PlanRequestStatus | None, *, limit: int, offset: int) -> tuple[list[PlanRequest], int]:
        conditions: list[ColumnElement[bool]] = [PlanRequestORM.status == status] if status else []
        total = await self._session.scalar(select(func.count()).select_from(PlanRequestORM).where(*conditions))
        rows = await self._session.scalars(
            select(PlanRequestORM)
            .where(*conditions)
            .order_by(PlanRequestORM.created_at, PlanRequestORM.id)
            .offset(offset)
            .limit(limit)
        )
        return [_to_request(row) for row in rows], total or 0

    async def add(self, request: PlanRequest) -> None:
        self._session.add(
            PlanRequestORM(
                id=request.id,
                workspace_id=request.workspace_id,
                requested_plan=request.requested_plan,
                status=request.status,
                created_at=request.created_at,
            )
        )
        await self._session.flush()

    async def save(self, request: PlanRequest) -> None:
        row = await self._session.get_one(PlanRequestORM, request.id)
        row.status, row.resolved_by, row.resolved_at = request.status, request.resolved_by, request.resolved_at
        await self._session.flush()

    async def cancel_open(self, workspace_id: UUID, user_id: UUID, now: datetime) -> None:
        await self._session.execute(
            update(PlanRequestORM)
            .where(PlanRequestORM.workspace_id == workspace_id, PlanRequestORM.status == PlanRequestStatus.OPEN)
            .values(status=PlanRequestStatus.CANCELLED, resolved_by=user_id, resolved_at=now)
        )


def _fill(row: SubscriptionORM, subscription: Subscription) -> SubscriptionORM:
    row.plan = subscription.plan
    row.status = subscription.status
    row.period_start = subscription.period_start
    row.period_end = subscription.period_end
    row.seats = subscription.seats
    row.interviews_per_seat = subscription.interviews_per_seat
    row.paid_subscription_id = subscription.paid_subscription_id
    return row


def _to_request(row: PlanRequestORM) -> PlanRequest:
    return PlanRequest(
        id=row.id,
        workspace_id=row.workspace_id,
        requested_plan=Plan(row.requested_plan),
        created_at=row.created_at,
        status=PlanRequestStatus(row.status),
        resolved_by=row.resolved_by,
        resolved_at=row.resolved_at,
    )
