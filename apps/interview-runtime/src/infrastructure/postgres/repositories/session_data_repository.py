from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncEngine

from src.domain.interfaces.repositories.session_data_repository import ISessionDataRepository
from src.infrastructure.postgres.tables import assessment_reviews, assessments, feedback, session_events, sessions

ERASED_TABLES = {
    "events": session_events,
    "assessments": assessments,
    "reviews": assessment_reviews,
    "feedback": feedback,
}


class SessionDataRepository(ISessionDataRepository):
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def erase(self, session_id: UUID) -> dict[str, int]:
        async with self._engine.begin() as connection:
            # The same lock as a write of the journal takes, so no event can appear between the deletions.
            await connection.execute(
                select(sessions.c.session_id).where(sessions.c.session_id == session_id).with_for_update()
            )
            deleted = {
                kind: (await connection.execute(delete(table).where(table.c.session_id == session_id))).rowcount
                for kind, table in ERASED_TABLES.items()
            }
            await connection.execute(delete(sessions).where(sessions.c.session_id == session_id))
        return deleted
