"""Reads for the module that starts interviews for a reason of its own. The caller has checked the access."""

from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select

from platform_core.billing.public import ReservationStatus, get_reservation_statuses
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.training.adapters.models import InterviewSessionORM
from platform_core.training.domain.session import SessionSource, SessionStatus


@dataclass(frozen=True, kw_only=True)
class SourcedSession:
    """``charge`` tells whether the interview is held, charged or given back. ``user_id`` is empty after the account
    is deleted."""

    id: UUID
    source: SessionSource
    user_id: UUID | None
    status: SessionStatus
    charge: ReservationStatus | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


async def find_sessions_by_source(
    kind: str, source_ids: Collection[UUID], uow: SqlAlchemyUnitOfWork
) -> list[SourcedSession]:
    """Return the sessions of every status, the oldest first."""
    found = await uow.session.execute(
        select(
            InterviewSessionORM.id,
            InterviewSessionORM.source_id,
            InterviewSessionORM.user_id,
            InterviewSessionORM.status,
            InterviewSessionORM.created_at,
            InterviewSessionORM.started_at,
            InterviewSessionORM.finished_at,
        )
        .where(InterviewSessionORM.source_kind == kind, InterviewSessionORM.source_id.in_(source_ids))
        .order_by(InterviewSessionORM.created_at, InterviewSessionORM.id)
    )
    rows = found.all()
    charges = await get_reservation_statuses([row.id for row in rows], uow)
    return [
        SourcedSession(
            id=row.id,
            source=SessionSource(kind, row.source_id),
            user_id=row.user_id,
            status=SessionStatus(row.status),
            charge=charges.get(row.id),
            created_at=row.created_at,
            started_at=row.started_at,
            finished_at=row.finished_at,
        )
        for row in rows
    ]


async def count_self_trainings(
    workspace_id: UUID, user_ids: Collection[UUID], uow: SqlAlchemyUnitOfWork
) -> dict[UUID, int]:
    """Count the interviews that people started on their own. One that failed through our fault does not count.

    An organization may know this number and nothing else about these interviews.
    """
    rows = await uow.session.execute(
        select(InterviewSessionORM.user_id, func.count())
        .where(
            InterviewSessionORM.workspace_id == workspace_id,
            InterviewSessionORM.user_id.in_(user_ids),
            InterviewSessionORM.source_id.is_(None),
            InterviewSessionORM.started_at.is_not(None),
            InterviewSessionORM.status != SessionStatus.FAILED,
        )
        .group_by(InterviewSessionORM.user_id)
    )
    counts: dict[UUID, int] = {user_id: count for user_id, count in rows}
    return {user_id: counts.get(user_id, 0) for user_id in user_ids}
