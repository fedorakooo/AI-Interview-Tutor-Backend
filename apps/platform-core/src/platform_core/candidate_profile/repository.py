from collections.abc import Collection
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import Delete, column, delete, func, select, table, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from platform_core.candidate_profile.entities import CvDocument, CvStatus
from platform_core.candidate_profile.interfaces import (
    ICvFileDeletionRepository,
    ICvRepository,
    ILegacyCvResultRepository,
)
from platform_core.candidate_profile.models import CvDocumentORM, CvFileDeletionORM, LegacyCvResultORM

# After a wait for a lock, the session must show the change of the other transaction and not the rows it read before.
FRESH = {"populate_existing": True}
MAX_DELETION_DELAY = timedelta(hours=1)

# TEMP(step-5.12): tables of user-management-service.
USER_CV_UPLOADS = table("user_cv_uploads", column("correlation_id"))
ASSESSMENT_CV_UPLOADS = table("assessment_cv_uploads", column("correlation_id"), column("s3_object_key"))
ERASED = "erased"


class CvRepository(ICvRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, cv: CvDocument) -> None:
        self._session.add(
            CvDocumentORM(
                id=cv.id,
                workspace_id=cv.workspace_id,
                user_id=cv.user_id,
                correlation_id=cv.correlation_id,
                object_key=cv.object_key,
                original_filename=cv.original_filename,
                status=cv.status,
                analysis_requested_at=cv.analysis_requested_at,
                created_at=cv.created_at,
                updated_at=cv.updated_at,
            )
        )
        await self._session.flush()

    async def save(self, cv: CvDocument) -> None:
        await self._session.execute(
            update(CvDocumentORM)
            .where(CvDocumentORM.id == cv.id)
            .values(
                status=cv.status,
                error_code=cv.error_code,
                data=cv.data,
                schema_version=cv.schema_version,
                analysis_requested_at=cv.analysis_requested_at,
                analysis_repeats=cv.analysis_repeats,
            )
        )

    async def get(self, workspace_id: UUID, user_id: UUID, cv_id: UUID) -> CvDocument | None:
        row = await self._session.scalar(
            select(CvDocumentORM).where(
                CvDocumentORM.workspace_id == workspace_id,
                CvDocumentORM.user_id == user_id,
                CvDocumentORM.id == cv_id,
            )
        )
        return _to_cv(row) if row else None

    async def find(self, workspace_id: UUID, user_id: UUID) -> list[CvDocument]:
        rows = await self._session.scalars(
            select(CvDocumentORM)
            .where(CvDocumentORM.workspace_id == workspace_id, CvDocumentORM.user_id == user_id)
            .order_by(CvDocumentORM.created_at.desc(), CvDocumentORM.id)
        )
        return [_to_cv(row) for row in rows]

    async def count(self, workspace_id: UUID, user_id: UUID) -> int:
        query = select(func.count()).where(CvDocumentORM.workspace_id == workspace_id, CvDocumentORM.user_id == user_id)
        return await self._session.scalar(query) or 0

    async def get_by_correlation_id(self, correlation_id: UUID, *, for_update: bool = False) -> CvDocument | None:
        query = select(CvDocumentORM).where(CvDocumentORM.correlation_id == correlation_id)
        if for_update:
            query = query.with_for_update()
        row = await self._session.scalar(query, execution_options=FRESH)
        return _to_cv(row) if row else None

    async def take_overdue(self, requested_before: datetime, limit: int) -> list[CvDocument]:
        rows = await self._session.scalars(
            select(CvDocumentORM)
            .where(CvDocumentORM.status == CvStatus.PENDING, CvDocumentORM.analysis_requested_at < requested_before)
            .order_by(CvDocumentORM.analysis_requested_at)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        return [_to_cv(row) for row in rows]

    async def find_stored_keys(self, keys: Collection[str]) -> set[str]:
        return set(
            await self._session.scalars(select(CvDocumentORM.object_key).where(CvDocumentORM.object_key.in_(keys)))
        )

    async def delete(self, *, user_id: UUID, workspace_id: UUID | None = None, cv_id: UUID | None = None) -> int:
        statement = delete(CvDocumentORM).where(CvDocumentORM.user_id == user_id)
        if workspace_id is not None:
            statement = statement.where(CvDocumentORM.workspace_id == workspace_id)
        if cv_id is not None:
            statement = statement.where(CvDocumentORM.id == cv_id)
        return await self._delete(statement)

    async def delete_from_workspace(self, workspace_id: UUID, created_before: datetime | None = None) -> int:
        statement = delete(CvDocumentORM).where(CvDocumentORM.workspace_id == workspace_id)
        if created_before is not None:
            statement = statement.where(CvDocumentORM.created_at < created_before)
        return await self._delete(statement)

    async def _delete(self, statement: Delete) -> int:
        result = await self._session.execute(
            statement.returning(CvDocumentORM.object_key, CvDocumentORM.correlation_id),
            execution_options={"synchronize_session": False},
        )
        deleted = result.all()
        if deleted:
            await self._session.execute(
                insert(CvFileDeletionORM)
                .values([{"object_key": row.object_key} for row in deleted])
                .on_conflict_do_nothing()
            )
            await self._session.execute(
                delete(USER_CV_UPLOADS).where(
                    USER_CV_UPLOADS.c.correlation_id.in_([row.correlation_id for row in deleted])
                )
            )
        return len(deleted)


class CvFileDeletionRepository(ICvFileDeletionRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, object_key: str) -> None:
        await self._session.execute(insert(CvFileDeletionORM).values(object_key=object_key).on_conflict_do_nothing())

    async def take(self, limit: int) -> list[str]:
        return list(
            await self._session.scalars(
                select(CvFileDeletionORM.object_key)
                .where(CvFileDeletionORM.next_attempt_at <= datetime.now(UTC))
                .order_by(CvFileDeletionORM.next_attempt_at)
                .limit(limit)
                .with_for_update(skip_locked=True)
            )
        )

    async def finish(self, object_key: str) -> None:
        await self._session.execute(delete(CvFileDeletionORM).where(CvFileDeletionORM.object_key == object_key))

    async def postpone(self, object_key: str) -> None:
        attempts = await self._session.scalar(
            select(CvFileDeletionORM.attempts).where(CvFileDeletionORM.object_key == object_key)
        )
        attempts = (attempts or 0) + 1
        delay = min(timedelta(seconds=5 * 2 ** min(attempts, 12)), MAX_DELETION_DELAY)
        await self._session.execute(
            update(CvFileDeletionORM)
            .where(CvFileDeletionORM.object_key == object_key)
            .values(attempts=attempts, next_attempt_at=datetime.now(UTC) + delay)
        )

    async def has_any(self, prefix: str) -> bool:
        found = await self._session.scalar(
            select(CvFileDeletionORM.object_key)
            .where(CvFileDeletionORM.object_key.startswith(prefix, autoescape=True))
            .limit(1)
        )
        return found is not None


class LegacyCvResultRepository(ILegacyCvResultRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def complete(self, correlation_id: UUID, data: dict[str, Any], schema_version: int) -> None:
        if not await self._is_expected(correlation_id):
            return
        values = {"status": "completed", "error_code": None, "data": data, "schema_version": schema_version}
        await self._session.execute(
            insert(LegacyCvResultORM)
            .values(correlation_id=correlation_id, **values)
            .on_conflict_do_update(
                index_elements=["correlation_id"],
                set_={**values, "updated_at": func.now()},
                where=LegacyCvResultORM.status == "failed",
            )
        )

    async def fail(self, correlation_id: UUID, error_code: str) -> None:
        if await self._is_expected(correlation_id):
            await self._session.execute(
                insert(LegacyCvResultORM)
                .values(correlation_id=correlation_id, status="failed", error_code=error_code)
                .on_conflict_do_nothing()
            )

    async def get_data(self, correlation_id: UUID) -> dict[str, Any] | None:
        return await self._session.scalar(
            select(LegacyCvResultORM.data).where(LegacyCvResultORM.correlation_id == correlation_id)
        )

    async def erase(self, correlation_id: UUID) -> None:
        values = {"status": ERASED, "error_code": None, "data": None, "schema_version": None}
        await self._session.execute(
            insert(LegacyCvResultORM)
            .values(correlation_id=correlation_id, **values)
            .on_conflict_do_update(index_elements=["correlation_id"], set_={**values, "updated_at": func.now()})
        )

    async def _is_expected(self, correlation_id: UUID) -> bool:
        query = select(ASSESSMENT_CV_UPLOADS.c.correlation_id).where(
            ASSESSMENT_CV_UPLOADS.c.correlation_id == correlation_id, ASSESSMENT_CV_UPLOADS.c.s3_object_key != ERASED
        )
        return await self._session.scalar(query) is not None


def _to_cv(row: CvDocumentORM) -> CvDocument:
    return CvDocument(
        id=row.id,
        workspace_id=row.workspace_id,
        user_id=row.user_id,
        correlation_id=row.correlation_id,
        object_key=row.object_key,
        original_filename=row.original_filename,
        status=CvStatus(row.status),
        error_code=row.error_code,
        data=row.data,
        schema_version=row.schema_version,
        analysis_requested_at=row.analysis_requested_at,
        analysis_repeats=row.analysis_repeats,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )
