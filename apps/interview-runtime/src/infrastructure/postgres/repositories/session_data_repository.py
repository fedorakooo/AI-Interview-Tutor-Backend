from uuid import UUID

from shared_models.interview import CvSnapshot
from sqlalchemy import Text, cast, delete, func, literal, update
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, Insert, insert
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
            await connection.execute(self.close_session(session_id))
            return {
                kind: (await connection.execute(delete(table).where(table.c.session_id == session_id))).rowcount
                for kind, table in ERASED_TABLES.items()
            }

    async def erase_cv(self, session_id: UUID) -> int:
        """The template can require a CV, so the context stays valid with an empty one and not without it."""
        path = literal(["context", "cv"], ARRAY(Text))
        empty_cv = cast(CvSnapshot().model_dump(mode="json"), JSONB)
        async with self._engine.begin() as connection:
            result = await connection.execute(
                update(session_events)
                .where(
                    session_events.c.session_id == session_id,
                    func.jsonb_typeof(session_events.c.payload["context"]["cv"]) == "object",
                )
                .values(payload=func.jsonb_set(session_events.c.payload, path, empty_cv))
            )
            return result.rowcount

    # The row stays without personal data: it refuses late writes and new connections of the erased session.
    @staticmethod
    def close_session(session_id: UUID) -> Insert:
        return (
            insert(sessions)
            .values(session_id=session_id, connection_epoch=1, erased_at=func.now())
            .on_conflict_do_update(
                index_elements=[sessions.c.session_id],
                set_={
                    "workspace_id": None,
                    "connection_epoch": sessions.c.connection_epoch + 1,
                    "erased_at": func.coalesce(sessions.c.erased_at, func.now()),
                    "updated_at": func.now(),
                },
            )
        )
