from datetime import datetime
from uuid import UUID

from sqlalchemy import ColumnElement, delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from platform_core.data_export.entities import DataExport, ExportStatus
from platform_core.data_export.interfaces import IDataExportRepository, IDataExportUnitOfWork
from platform_core.data_export.models import DataExportORM
from platform_core.platform.audit.log import IAuditLog, SqlAlchemyAuditLog

CHANGING_FIELDS = ("status", "attempts", "next_attempt_at", "expires_at", "token_hash", "link_expires_at")


class DataExportRepository(IDataExportRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, export: DataExport) -> None:
        self._session.add(
            DataExportORM(
                id=export.id,
                user_id=export.user_id,
                object_key=export.object_key,
                requested_at=export.requested_at,
                **{name: getattr(export, name) for name in CHANGING_FIELDS},
            )
        )
        await self._session.flush()

    async def save(self, export: DataExport) -> None:
        row = await self._session.get_one(DataExportORM, export.id)
        for name in CHANGING_FIELDS:
            setattr(row, name, getattr(export, name))
        await self._session.flush()

    async def get(self, export_id: UUID) -> DataExport | None:
        return await self._find(DataExportORM.id == export_id, for_update=True)

    async def get_by_user(self, user_id: UUID, *, for_update: bool = False) -> DataExport | None:
        return await self._find(DataExportORM.user_id == user_id, for_update=for_update)

    async def get_by_token(self, token_hash: str) -> DataExport | None:
        return await self._find(DataExportORM.token_hash == token_hash, for_update=False)

    async def take_due(self, now: datetime) -> DataExport | None:
        return await self._take(DataExportORM.next_attempt_at, now)

    async def take_expired(self, now: datetime) -> DataExport | None:
        return await self._take(DataExportORM.expires_at, now)

    async def delete(self, export_id: UUID) -> None:
        await self._session.execute(delete(DataExportORM).where(DataExportORM.id == export_id))

    async def _find(self, condition: ColumnElement[bool], *, for_update: bool) -> DataExport | None:
        query = select(DataExportORM).where(condition)
        if for_update:
            query = query.with_for_update()
        row = await self._session.scalar(query.execution_options(populate_existing=True))
        return _to_export(row) if row else None

    async def _take(self, moment: InstrumentedAttribute[datetime | None], now: datetime) -> DataExport | None:
        row = await self._session.scalar(
            select(DataExportORM).where(moment <= now).order_by(moment).limit(1).with_for_update(skip_locked=True)
        )
        return _to_export(row) if row else None


class DataExportUnitOfWork(IDataExportUnitOfWork):
    @property
    def exports(self) -> IDataExportRepository:
        return DataExportRepository(self.session)

    @property
    def audit(self) -> IAuditLog:
        return SqlAlchemyAuditLog(self.session)


def _to_export(row: DataExportORM) -> DataExport:
    return DataExport(
        id=row.id,
        user_id=row.user_id,
        object_key=row.object_key,
        requested_at=row.requested_at,
        status=ExportStatus(row.status),
        attempts=row.attempts,
        next_attempt_at=row.next_attempt_at,
        expires_at=row.expires_at,
        token_hash=row.token_hash,
        link_expires_at=row.link_expires_at,
    )
