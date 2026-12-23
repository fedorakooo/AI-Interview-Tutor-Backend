from dataclasses import dataclass, field
from uuid import UUID

from shared_models.interview import InterviewContext

from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.training.adapters.session_repository import SessionRepository
from platform_core.training.domain.session import SessionSource


@dataclass(frozen=True)
class SessionDetails:
    """``user_id`` and ``context`` are empty after the account of the person is deleted."""

    id: UUID
    workspace_id: UUID
    user_id: UUID | None
    source: SessionSource | None
    context: InterviewContext | None = field(repr=False)


async def get_session_details(session_id: UUID, uow: SqlAlchemyUnitOfWork) -> SessionDetails | None:
    """Check no access, so it is only for the work that follows an interview."""
    session = await SessionRepository(uow.session).get(session_id)
    if session is None:
        return None
    return SessionDetails(session.id, session.workspace_id, session.user_id, session.source, session.context)
