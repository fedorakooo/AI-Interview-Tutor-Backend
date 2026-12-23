from collections.abc import Mapping
from typing import Any
from uuid import UUID

from sqlalchemy import select

from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.training.adapters.models import InterviewSessionORM

type TopicReasons = Mapping[str, Mapping[str, Any]]


async def get_topic_reasons(session_id: UUID, uow: SqlAlchemyUnitOfWork) -> TopicReasons:
    """Return why the topics of an interview were chosen, by their ids. A usual interview has none. Check no access."""
    return (
        await uow.session.scalar(select(InterviewSessionORM.topic_reasons).where(InterviewSessionORM.id == session_id))
        or {}
    )


async def find_topic_reasons(workspace_id: UUID, user_id: UUID, uow: SqlAlchemyUnitOfWork) -> dict[UUID, TopicReasons]:
    """Return the reasons of all interviews of one person that have them, the oldest first. Check no access."""
    rows = await uow.session.execute(
        select(InterviewSessionORM.id, InterviewSessionORM.topic_reasons)
        .where(
            InterviewSessionORM.workspace_id == workspace_id,
            InterviewSessionORM.user_id == user_id,
            InterviewSessionORM.topic_reasons.is_not(None),
        )
        .order_by(InterviewSessionORM.created_at, InterviewSessionORM.id)
    )
    return {session_id: reasons for session_id, reasons in rows}
