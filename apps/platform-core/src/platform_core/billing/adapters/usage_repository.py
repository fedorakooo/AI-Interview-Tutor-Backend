from collections.abc import Collection
from datetime import datetime
from uuid import UUID

from sqlalchemy import ColumnElement, ScalarSelect, Select, and_, case, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from platform_core.billing.adapters.models import CreditLedgerORM, ModelPriceORM, UsagePeriodORM, UsageReservationORM
from platform_core.billing.adapters.payment_models import InterviewPackORM
from platform_core.billing.application.interfaces import (
    ICreditLedger,
    IReservationRepository,
    IUsagePeriodRepository,
    UsageMismatch,
)
from platform_core.billing.domain.credits import LedgerEntry, ModelPrice
from platform_core.billing.domain.plans import Plan
from platform_core.billing.domain.reservation import Reservation, ReservationStatus
from platform_core.billing.domain.usage_period import UsageChange, UsagePeriod

# The counters change in SQL, so the rows that the session read before are never a source of their values.
FRESH = {"populate_existing": True}
IN_DATABASE_ONLY = {"synchronize_session": False}


class UsagePeriodRepository(IUsagePeriodRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def find(self, period: UsagePeriod) -> UsagePeriod | None:
        row = await self._session.scalar(select(UsagePeriodORM).where(*_same_period(period)), execution_options=FRESH)
        return _to_period(row) if row else None

    async def open(self, period: UsagePeriod) -> UsagePeriod:
        query = select(UsagePeriodORM).where(*_same_period(period)).with_for_update()
        row = await self._session.scalar(query, execution_options=FRESH)
        if row is None:
            # It waits for a parallel transaction that creates the same period, and then the query below finds its row.
            await self._session.execute(
                insert(UsagePeriodORM)
                .values(
                    id=period.id,
                    workspace_id=period.workspace_id,
                    plan=period.plan,
                    starts_at=period.starts_at,
                    ends_at=period.ends_at,
                    interview_limit=period.interview_limit,
                )
                .on_conflict_do_nothing()
            )
            row = (await self._session.scalars(query, execution_options=FRESH)).one()
        return _to_period(row)

    async def lock(self, period_id: UUID) -> None:
        await self._session.execute(select(UsagePeriodORM.id).where(UsagePeriodORM.id == period_id).with_for_update())

    async def raise_limit(self, period_id: UUID, limit: int) -> None:
        await self._session.execute(
            update(UsagePeriodORM)
            .where(UsagePeriodORM.id == period_id, UsagePeriodORM.interview_limit < limit)
            .values(interview_limit=limit),
            execution_options=IN_DATABASE_ONLY,
        )

    async def try_reserve(self, period_id: UUID, amount: int) -> bool:
        reserved = await self._session.scalar(
            update(UsagePeriodORM)
            .where(
                UsagePeriodORM.id == period_id,
                UsagePeriodORM.used + UsagePeriodORM.reserved + amount <= UsagePeriodORM.interview_limit,
            )
            .values(reserved=UsagePeriodORM.reserved + amount)
            .returning(UsagePeriodORM.reserved),
            execution_options=IN_DATABASE_ONLY,
        )
        return reserved is not None

    async def change(self, period_id: UUID, change: UsageChange) -> UsagePeriod:
        await self._session.execute(
            update(UsagePeriodORM)
            .where(UsagePeriodORM.id == period_id)
            .values(used=UsagePeriodORM.used + change.used, reserved=UsagePeriodORM.reserved + change.reserved),
            execution_options=IN_DATABASE_ONLY,
        )
        return _to_period(await self._session.get_one(UsagePeriodORM, period_id, populate_existing=True))

    async def save_threshold(self, period: UsagePeriod) -> None:
        await self._session.execute(
            update(UsagePeriodORM)
            .where(UsagePeriodORM.id == period.id)
            .values(notified_percent=period.notified_percent),
            execution_options=IN_DATABASE_ONLY,
        )


class ReservationRepository(IReservationRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, operation_id: UUID) -> Reservation | None:
        found = (
            await self._session.execute(
                select(UsageReservationORM, UsagePeriodORM.workspace_id)
                .join(UsagePeriodORM, UsagePeriodORM.id == UsageReservationORM.period_id)
                .where(UsageReservationORM.operation_id == operation_id),
                execution_options=FRESH,
            )
        ).one_or_none()
        if found is None:
            return None
        row, workspace_id = found
        return Reservation(
            id=row.id,
            operation_id=row.operation_id,
            workspace_id=workspace_id,
            period_id=row.period_id,
            amount=row.amount,
            expires_at=row.expires_at,
            status=ReservationStatus(row.status),
            pack_id=row.pack_id,
        )

    async def get_statuses(self, operation_ids: Collection[UUID]) -> dict[UUID, ReservationStatus]:
        rows = await self._session.execute(
            select(UsageReservationORM.operation_id, UsageReservationORM.status).where(
                UsageReservationORM.operation_id.in_(operation_ids)
            )
        )
        return {row.operation_id: ReservationStatus(row.status) for row in rows}

    async def add(self, reservation: Reservation) -> bool:
        added = await self._session.scalar(
            insert(UsageReservationORM)
            .values(
                id=reservation.id,
                operation_id=reservation.operation_id,
                period_id=reservation.period_id,
                pack_id=reservation.pack_id,
                amount=reservation.amount,
                status=reservation.status,
                expires_at=reservation.expires_at,
            )
            .on_conflict_do_nothing(constraint="uq_usage_reservations_operation_id")
            .returning(UsageReservationORM.id)
        )
        return added is not None

    async def save_status(self, reservation: Reservation) -> None:
        await self._session.execute(
            update(UsageReservationORM)
            .where(UsageReservationORM.id == reservation.id)
            .values(status=reservation.status),
            execution_options=IN_DATABASE_ONLY,
        )


class CreditLedger(ICreditLedger):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, entry: LedgerEntry) -> None:
        await self._session.execute(
            insert(CreditLedgerORM)
            .values(
                entry_id=entry.entry_id,
                kind=entry.kind,
                workspace_id=entry.workspace_id,
                period_id=entry.period_id,
                pack_id=entry.pack_id,
                operation_id=entry.operation_id,
                interviews=entry.interviews,
                provider=entry.provider,
                model=entry.model,
                input_tokens=entry.input_tokens,
                output_tokens=entry.output_tokens,
                amount_microdollars=entry.amount,
                unpriced=entry.amount is None,
                occurred_at=entry.occurred_at,
            )
            .on_conflict_do_nothing(constraint="uq_credit_ledger_entry_id")
        )

    async def get_price(self, provider: str, model: str, moment: datetime) -> ModelPrice | None:
        row = await self._session.scalar(
            select(ModelPriceORM)
            .where(
                ModelPriceORM.provider == provider,
                ModelPriceORM.model == model,
                ModelPriceORM.effective_from <= moment,
            )
            .order_by(ModelPriceORM.effective_from.desc())
            .limit(1)
        )
        return ModelPrice(row.input_price, row.output_price) if row else None

    async def find_mismatches(self) -> list[UsageMismatch]:
        in_periods = _select_mismatches(
            UsagePeriodORM,
            and_(UsageReservationORM.period_id == UsagePeriodORM.id, UsageReservationORM.pack_id.is_(None)),
            and_(CreditLedgerORM.period_id == UsagePeriodORM.id, CreditLedgerORM.pack_id.is_(None)),
        )
        in_packs = _select_mismatches(
            InterviewPackORM,
            UsageReservationORM.pack_id == InterviewPackORM.id,
            CreditLedgerORM.pack_id == InterviewPackORM.id,
        )
        found = [UsageMismatch(*row) for row in await self._session.execute(in_periods)]
        for pack_id, used, reserved, charged, settled, held in await self._session.execute(in_packs):
            found.append(UsageMismatch(None, used, reserved, charged, settled, held, pack_id))
        return found


def _select_mismatches(
    counters: type[UsagePeriodORM] | type[InterviewPackORM],
    is_own_reservation: ColumnElement[bool],
    is_own_entry: ColumnElement[bool],
) -> Select[tuple[UUID, int, int, int, int, int]]:
    """One statement sees one state of the three tables, so running transactions cannot cause a false mismatch."""

    def sum_reservations(status: ReservationStatus) -> ScalarSelect[int]:
        amount = case((UsageReservationORM.status == status, UsageReservationORM.amount), else_=0)
        query = select(func.coalesce(func.sum(amount), 0)).where(is_own_reservation)
        return query.correlate(counters).scalar_subquery()

    settled, held = sum_reservations(ReservationStatus.SETTLED), sum_reservations(ReservationStatus.RESERVED)
    entries = select(func.coalesce(func.sum(CreditLedgerORM.interviews), 0)).where(is_own_entry)
    charged = entries.correlate(counters).scalar_subquery()
    return (
        select(counters.id, counters.used, counters.reserved, charged, settled, held)
        .where(or_(counters.used != charged, counters.used != settled, counters.reserved != held))
        .order_by(counters.id)
    )


def _same_period(period: UsagePeriod) -> list[ColumnElement[bool]]:
    conditions = [UsagePeriodORM.workspace_id == period.workspace_id, UsagePeriodORM.plan == period.plan]
    # A workspace has one trial, so its start does not matter.
    return conditions if period.plan == Plan.TRIAL else [*conditions, UsagePeriodORM.starts_at == period.starts_at]


def _to_period(row: UsagePeriodORM) -> UsagePeriod:
    return UsagePeriod(
        id=row.id,
        workspace_id=row.workspace_id,
        plan=Plan(row.plan),
        starts_at=row.starts_at,
        ends_at=row.ends_at,
        interview_limit=row.interview_limit,
        used=row.used,
        reserved=row.reserved,
        notified_percent=row.notified_percent,
    )
