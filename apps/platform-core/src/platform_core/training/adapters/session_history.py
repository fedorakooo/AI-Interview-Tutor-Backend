from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from contracts.interview import InterviewLanguage, InterviewLevel
from sqlalchemy import Select, literal, select, tuple_

from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.platform.pagination import Cursor
from platform_core.training.adapters.models import InterviewSessionORM, TrainingTemplateVersionORM
from platform_core.training.domain.session import SessionStatus


@dataclass(frozen=True, kw_only=True)
class SessionSummary:
    id: UUID
    title: str
    status: SessionStatus
    level: InterviewLevel
    language: InterviewLanguage
    template_version_id: UUID | None
    created_at: datetime
    start_deadline: datetime
    started_at: datetime | None
    finished_at: datetime | None


@dataclass(frozen=True, kw_only=True)
class FinishedSession:
    """``template_id`` is the same for every version of a template and empty for an interview from a pasted text."""

    id: UUID
    template_id: UUID | None
    level: InterviewLevel
    finished_at: datetime


async def find_own_sessions(
    workspace_id: UUID, user_id: UUID, uow: SqlAlchemyUnitOfWork, *, limit: int, after: Cursor | None = None
) -> Sequence[SessionSummary]:
    """Return the sessions of one person, the newest first. The caller has checked the access to the workspace."""
    query = _select_own_sessions(workspace_id, user_id)
    if after is not None:
        position = tuple_(InterviewSessionORM.created_at, InterviewSessionORM.id)
        last = tuple_(
            literal(after.created_at, InterviewSessionORM.created_at.type),
            literal(after.id, InterviewSessionORM.id.type),
        )
        query = query.where(position < last)
    rows = await uow.session.execute(
        query.order_by(InterviewSessionORM.created_at.desc(), InterviewSessionORM.id.desc()).limit(limit)
    )
    return [_to_summary(row) for row in rows]


async def get_own_session(
    workspace_id: UUID, user_id: UUID, session_id: UUID, uow: SqlAlchemyUnitOfWork
) -> SessionSummary | None:
    """A session of another person or another workspace looks missing."""
    rows = await uow.session.execute(
        _select_own_sessions(workspace_id, user_id).where(InterviewSessionORM.id == session_id)
    )
    row = rows.one_or_none()
    return _to_summary(row) if row else None


async def find_own_finished_sessions(
    workspace_id: UUID, user_id: UUID, uow: SqlAlchemyUnitOfWork
) -> Sequence[FinishedSession]:
    """Return every ended interview of one person that can have a result, in no special order.

    The caller has checked the access to the workspace.
    """
    rows = await uow.session.execute(
        select(
            InterviewSessionORM.id,
            TrainingTemplateVersionORM.template_id,
            InterviewSessionORM.context["level"].astext.label("level"),
            InterviewSessionORM.finished_at,
        )
        .outerjoin(TrainingTemplateVersionORM, TrainingTemplateVersionORM.id == InterviewSessionORM.template_version_id)
        .where(
            InterviewSessionORM.workspace_id == workspace_id,
            InterviewSessionORM.user_id == user_id,
            InterviewSessionORM.status.in_((SessionStatus.COMPLETED, SessionStatus.ABANDONED)),
        )
    )
    return [
        FinishedSession(
            id=row.id, template_id=row.template_id, level=InterviewLevel(row.level), finished_at=row.finished_at
        )
        for row in rows
    ]


def _select_own_sessions(workspace_id: UUID, user_id: UUID) -> Select[Any]:
    # The context holds a copy of the CV and the whole template, so only two of its values are read.
    return select(
        InterviewSessionORM.id,
        InterviewSessionORM.title,
        InterviewSessionORM.status,
        InterviewSessionORM.context["level"].astext.label("level"),
        InterviewSessionORM.context["language"].astext.label("language"),
        InterviewSessionORM.template_version_id,
        InterviewSessionORM.created_at,
        InterviewSessionORM.start_deadline,
        InterviewSessionORM.started_at,
        InterviewSessionORM.finished_at,
    ).where(InterviewSessionORM.workspace_id == workspace_id, InterviewSessionORM.user_id == user_id)


def _to_summary(row: Any) -> SessionSummary:
    return SessionSummary(
        id=row.id,
        title=row.title,
        status=SessionStatus(row.status),
        level=InterviewLevel(row.level),
        language=InterviewLanguage(row.language),
        template_version_id=row.template_version_id,
        created_at=row.created_at,
        start_deadline=row.start_deadline,
        started_at=row.started_at,
        finished_at=row.finished_at,
    )
