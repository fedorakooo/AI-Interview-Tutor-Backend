from datetime import datetime
from uuid import UUID

from shared_models.interview import CvSnapshot, InterviewContext
from sqlalchemy import Text, case, cast, delete, func, literal, select, update
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.dml import ReturningDelete, ReturningUpdate

from platform_core.training.adapters.models import InterviewSessionORM
from platform_core.training.application.interfaces import ISessionRepository, Session
from platform_core.training.domain.session import ACTIVE_STATUSES, InterviewSession, SessionSource, SessionStatus


class SessionRepository(ISessionRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, session_id: UUID, *, for_update: bool = False) -> Session | None:
        query = select(InterviewSessionORM).where(InterviewSessionORM.id == session_id)
        if for_update:
            query = query.with_for_update()
        row = await self._session.scalar(query.execution_options(populate_existing=True))
        return _to_session(row) if row else None

    async def get_by_key(self, workspace_id: UUID, user_id: UUID, idempotency_key: str) -> Session | None:
        row = await self._session.scalar(
            select(InterviewSessionORM).where(
                InterviewSessionORM.workspace_id == workspace_id,
                InterviewSessionORM.user_id == user_id,
                InterviewSessionORM.idempotency_key == idempotency_key,
            )
        )
        return _to_session(row) if row else None

    async def get_active_id(self, workspace_id: UUID, user_id: UUID) -> UUID | None:
        found: UUID | None = await self._session.scalar(
            select(InterviewSessionORM.id).where(
                InterviewSessionORM.workspace_id == workspace_id,
                InterviewSessionORM.user_id == user_id,
                InterviewSessionORM.status.in_(ACTIVE_STATUSES),
            )
        )
        return found

    async def take_overdue(self, deadline_before: datetime) -> Session | None:
        row = await self._session.scalar(
            select(InterviewSessionORM)
            .where(
                InterviewSessionORM.status == SessionStatus.CREATED,
                InterviewSessionORM.start_deadline <= deadline_before,
            )
            .order_by(InterviewSessionORM.start_deadline)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        return _to_session(row) if row else None

    async def add(self, session: Session) -> None:
        assert session.context is not None
        self._session.add(
            InterviewSessionORM(
                id=session.id,
                workspace_id=session.workspace_id,
                user_id=session.user_id,
                template_version_id=session.template_version_id,
                title=session.title,
                status=session.status,
                source_kind=session.source.kind if session.source else None,
                source_id=session.source.id if session.source else None,
                context=session.context.model_dump(mode="json"),
                topic_reasons=session.topic_reasons,
                idempotency_key=session.idempotency_key,
                request_hash=session.request_hash,
                created_at=session.created_at,
                start_deadline=session.start_deadline,
                started_at=session.started_at,
                finished_at=session.finished_at,
            )
        )
        await self._session.flush()

    async def save(self, session: Session) -> None:
        row = await self._session.get_one(InterviewSessionORM, session.id)
        row.status, row.started_at, row.finished_at = session.status, session.started_at, session.finished_at
        await self._session.flush()

    async def erase_person(self, user_id: UUID, now: datetime) -> list[UUID]:
        # Without a template the title comes from the text that the person pasted.
        title = case((InterviewSessionORM.template_version_id.is_(None), ""), else_=InterviewSessionORM.title)
        return await self._change(
            update(InterviewSessionORM)
            .where(InterviewSessionORM.user_id == user_id)
            .values(
                user_id=None, context=None, topic_reasons=None, title=title, texts_expire_at=None, texts_erased_at=now
            )
            .returning(InterviewSessionORM.id)
        )

    async def limit_texts(self, workspace_id: UUID, user_id: UUID, expire_at: datetime) -> list[UUID]:
        own = (InterviewSessionORM.workspace_id == workspace_id, InterviewSessionORM.user_id == user_id)
        await self._change(
            update(InterviewSessionORM)
            .where(*own, InterviewSessionORM.texts_erased_at.is_(None), InterviewSessionORM.texts_expire_at.is_(None))
            .values(texts_expire_at=expire_at)
            .returning(InterviewSessionORM.id)
        )
        # The template can require a CV, so the context stays valid with an empty one and not without it.
        empty_cv = cast(CvSnapshot().model_dump(mode="json"), JSONB)
        return await self._change(
            update(InterviewSessionORM)
            .where(*own, func.jsonb_typeof(InterviewSessionORM.context["cv"]) == "object")
            .values(context=func.jsonb_set(InterviewSessionORM.context, literal(["cv"], ARRAY(Text)), empty_cv))
            .returning(InterviewSessionORM.id)
        )

    async def keep_texts(self, workspace_id: UUID, user_id: UUID, now: datetime) -> None:
        await self._change(
            update(InterviewSessionORM)
            .where(
                InterviewSessionORM.workspace_id == workspace_id,
                InterviewSessionORM.user_id == user_id,
                InterviewSessionORM.texts_expire_at > now,
            )
            .values(texts_expire_at=None)
            .returning(InterviewSessionORM.id)
        )

    async def take_expired_texts(self, now: datetime, limit: int) -> list[UUID]:
        expired = (
            select(InterviewSessionORM.id)
            .where(InterviewSessionORM.texts_expire_at <= now)
            .order_by(InterviewSessionORM.texts_expire_at)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        return await self._change(
            update(InterviewSessionORM)
            .where(InterviewSessionORM.id.in_(expired))
            .values(topic_reasons=None, texts_expire_at=None, texts_erased_at=now)
            .returning(InterviewSessionORM.id)
        )

    async def delete_finished(self, workspace_id: UUID, finished_before: datetime) -> list[UUID]:
        finished_at = func.coalesce(InterviewSessionORM.finished_at, InterviewSessionORM.start_deadline)
        return await self._change(
            delete(InterviewSessionORM)
            .where(InterviewSessionORM.workspace_id == workspace_id, finished_at < finished_before)
            .returning(InterviewSessionORM.id)
        )

    async def delete(self, session_id: UUID) -> None:
        await self._change(
            delete(InterviewSessionORM).where(InterviewSessionORM.id == session_id).returning(InterviewSessionORM.id)
        )

    async def delete_all(self, workspace_id: UUID) -> list[UUID]:
        return await self._change(
            delete(InterviewSessionORM)
            .where(InterviewSessionORM.workspace_id == workspace_id)
            .returning(InterviewSessionORM.id)
        )

    async def _change(self, statement: ReturningUpdate[tuple[UUID]] | ReturningDelete[tuple[UUID]]) -> list[UUID]:
        return list(await self._session.scalars(statement, execution_options={"synchronize_session": False}))


def _to_session(row: InterviewSessionORM) -> Session:
    source = None
    if row.source_kind is not None and row.source_id is not None:
        source = SessionSource(row.source_kind, row.source_id)
    return InterviewSession(
        id=row.id,
        workspace_id=row.workspace_id,
        user_id=row.user_id,
        title=row.title,
        template_version_id=row.template_version_id,
        source=source,
        context=InterviewContext.model_validate(row.context) if row.context is not None else None,
        topic_reasons=row.topic_reasons,
        idempotency_key=row.idempotency_key,
        request_hash=row.request_hash,
        created_at=row.created_at,
        start_deadline=row.start_deadline,
        status=SessionStatus(row.status),
        started_at=row.started_at,
        finished_at=row.finished_at,
    )
