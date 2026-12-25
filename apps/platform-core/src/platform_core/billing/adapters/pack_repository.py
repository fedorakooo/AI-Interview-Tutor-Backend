from datetime import datetime
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from platform_core.billing.adapters.payment_models import InterviewPackORM
from platform_core.billing.application.interfaces import IPackRepository
from platform_core.billing.domain.packs import InterviewPack
from platform_core.billing.domain.usage_period import UsageChange

# The counters change in SQL, so the rows that the session read before are never a source of their values.
FRESH = {"populate_existing": True}
IN_DATABASE_ONLY = {"synchronize_session": False}


class PackRepository(IPackRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def find_active(self, workspace_id: UUID, now: datetime, *, for_update: bool = False) -> list[InterviewPack]:
        query = (
            select(InterviewPackORM)
            .where(InterviewPackORM.workspace_id == workspace_id, InterviewPackORM.expires_at > now)
            .order_by(InterviewPackORM.expires_at, InterviewPackORM.id)
        )
        if for_update:
            query = query.with_for_update()
        return [_to_pack(row) for row in await self._session.scalars(query, execution_options=FRESH)]

    async def find_all_active(self, now: datetime) -> list[InterviewPack]:
        query = select(InterviewPackORM).where(InterviewPackORM.expires_at > now).order_by(InterviewPackORM.id)
        return [_to_pack(row) for row in await self._session.scalars(query, execution_options=FRESH)]

    async def get_by_payment(self, payment_id: str, *, for_update: bool = False) -> InterviewPack | None:
        query = select(InterviewPackORM).where(InterviewPackORM.payment_id == payment_id)
        if for_update:
            query = query.with_for_update()
        row = await self._session.scalar(query, execution_options=FRESH)
        return _to_pack(row) if row else None

    async def add(self, pack: InterviewPack) -> None:
        self._session.add(
            InterviewPackORM(
                id=pack.id,
                workspace_id=pack.workspace_id,
                payment_id=pack.payment_id,
                interviews=pack.interviews,
                refunded=pack.refunded,
                purchased_at=pack.purchased_at,
                expires_at=pack.expires_at,
            )
        )
        await self._session.flush()

    async def save_refunded(self, pack: InterviewPack) -> None:
        await self._session.execute(
            update(InterviewPackORM).where(InterviewPackORM.id == pack.id).values(refunded=pack.refunded),
            execution_options=IN_DATABASE_ONLY,
        )

    async def change(self, pack_id: UUID, change: UsageChange) -> None:
        await self._session.execute(
            update(InterviewPackORM)
            .where(InterviewPackORM.id == pack_id)
            .values(used=InterviewPackORM.used + change.used, reserved=InterviewPackORM.reserved + change.reserved),
            execution_options=IN_DATABASE_ONLY,
        )


def _to_pack(row: InterviewPackORM) -> InterviewPack:
    return InterviewPack(
        id=row.id,
        workspace_id=row.workspace_id,
        payment_id=row.payment_id,
        interviews=row.interviews,
        refunded=row.refunded,
        used=row.used,
        reserved=row.reserved,
        purchased_at=row.purchased_at,
        expires_at=row.expires_at,
    )
