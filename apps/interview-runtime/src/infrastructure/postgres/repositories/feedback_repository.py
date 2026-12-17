from uuid import UUID

from shared_models.assessment import FeedbackView
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncEngine

from src.domain.entities.feedback_entry import FeedbackEntry
from src.domain.interfaces.repositories.feedback_repository import IFeedbackRepository
from src.infrastructure.mappers.feedback_mapper import FeedbackMapper
from src.infrastructure.postgres.json_document import storable
from src.infrastructure.postgres.statements import is_erased
from src.infrastructure.postgres.tables import feedback as feedback_table


# TEMP(step-5.12): the feedback of the old path.
class FeedbackRepository(IFeedbackRepository):
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def latest(self, session_id: UUID) -> FeedbackEntry | None:
        query = (
            select(feedback_table.c.payload)
            .where(feedback_table.c.session_id == session_id)
            .order_by(feedback_table.c.version.desc())
            .limit(1)
        )
        async with self._engine.connect() as connection:
            payload = await connection.scalar(query)
        return FeedbackMapper.to_domain(FeedbackView.model_validate(payload)) if payload else None

    async def append(self, feedback: FeedbackEntry) -> bool:
        statement = (
            insert(feedback_table)
            .values(
                session_id=feedback.session_id,
                version=feedback.version,
                payload=storable(FeedbackMapper.to_contract(feedback).model_dump(mode="json")),
                created_at=feedback.created_at,
            )
            .on_conflict_do_nothing(index_elements=[feedback_table.c.session_id, feedback_table.c.version])
            .returning(feedback_table.c.version)
        )
        async with self._engine.begin() as connection:
            if await is_erased(connection, feedback.session_id):
                return False
            return await connection.scalar(statement) is not None
