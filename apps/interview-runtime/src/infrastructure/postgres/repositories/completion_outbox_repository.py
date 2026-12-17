from uuid import UUID

from shared_models.assessment import AssessmentCompleted as ContractAssessmentCompleted
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncEngine

from src.domain.events.assessment_completed import AssessmentCompleted
from src.domain.interfaces.repositories.completion_outbox_repository import ICompletionOutboxRepository
from src.infrastructure.mappers.assessment_completed_mapper import AssessmentCompletedMapper
from src.infrastructure.postgres.errors import storage_errors
from src.infrastructure.postgres.json_document import storable
from src.infrastructure.postgres.tables import outbox_messages

DEFAULT_EXCHANGE = ""
MESSAGE_TYPE = ContractAssessmentCompleted.__name__


class CompletionOutboxRepository(ICompletionOutboxRepository):
    def __init__(self, engine: AsyncEngine, queue_name: str) -> None:
        self._engine = engine
        self._queue_name = queue_name

    async def enqueue(self, event: AssessmentCompleted) -> None:
        statement = (
            insert(outbox_messages)
            .values(
                message_id=event.event_id,
                message_type=MESSAGE_TYPE,
                exchange=DEFAULT_EXCHANGE,
                routing_key=self._queue_name,
                body=storable(AssessmentCompletedMapper.to_contract(event).model_dump(mode="json")),
            )
            .on_conflict_do_nothing(constraint="uq_outbox_messages_destination_message")
        )
        with storage_errors():
            async with self._engine.begin() as connection:
                await connection.execute(statement)

    async def list_pending(self, limit: int) -> list[AssessmentCompleted]:
        query = (
            select(outbox_messages.c.body)
            .where(outbox_messages.c.published_at.is_(None), outbox_messages.c.message_type == MESSAGE_TYPE)
            .order_by(outbox_messages.c.id)
            .limit(limit)
        )
        with storage_errors():
            async with self._engine.connect() as connection:
                bodies = (await connection.scalars(query)).all()
        return [
            AssessmentCompletedMapper.to_domain(ContractAssessmentCompleted.model_validate(body)) for body in bodies
        ]

    async def mark_published(self, event_id: UUID) -> None:
        statement = (
            update(outbox_messages)
            .where(outbox_messages.c.message_id == event_id, outbox_messages.c.message_type == MESSAGE_TYPE)
            .values(published_at=func.now())
        )
        with storage_errors():
            async with self._engine.begin() as connection:
                await connection.execute(statement)
