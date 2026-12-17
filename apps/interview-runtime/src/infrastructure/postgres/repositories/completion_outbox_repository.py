from uuid import UUID

from shared_models.assessment import AssessmentCompleted as ContractAssessmentCompleted
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncEngine

from src.domain.events.assessment_completed import AssessmentCompleted
from src.domain.interfaces.repositories.completion_outbox_repository import ICompletionOutboxRepository
from src.infrastructure.mappers.assessment_completed_mapper import AssessmentCompletedMapper
from src.infrastructure.mappers.outbox_message_row_mapper import ASSESSMENT_COMPLETED, OutboxMessageRowMapper
from src.infrastructure.postgres.errors import storage_errors
from src.infrastructure.postgres.statements import insert_messages
from src.infrastructure.postgres.tables import outbox_messages

# Two seconds after the first failure, then twice as long every time, up to five minutes, as in Platform Core.
NEXT_ATTEMPT_AT = text("now() + make_interval(secs => least(2 ^ least(attempts + 1, 10), 300))")


class CompletionOutboxRepository(ICompletionOutboxRepository):
    def __init__(self, engine: AsyncEngine, message_mapper: OutboxMessageRowMapper) -> None:
        self._engine = engine
        self._message_mapper = message_mapper

    async def enqueue(self, event: AssessmentCompleted) -> None:
        with storage_errors():
            async with self._engine.begin() as connection:
                await connection.execute(insert_messages(self._message_mapper, [event]))

    async def list_pending(self, limit: int) -> list[AssessmentCompleted]:
        query = (
            select(outbox_messages.c.body)
            .where(
                outbox_messages.c.published_at.is_(None),
                outbox_messages.c.next_attempt_at <= func.now(),
                outbox_messages.c.message_type == ASSESSMENT_COMPLETED,
            )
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
        await self._update(event_id, published_at=func.now())

    async def mark_failed(self, event_id: UUID, error: str) -> None:
        await self._update(
            event_id,
            attempts=outbox_messages.c.attempts + 1,
            last_error=error[:128],
            next_attempt_at=NEXT_ATTEMPT_AT,
        )

    async def _update(self, event_id: UUID, **values: object) -> None:
        statement = (
            update(outbox_messages)
            .where(outbox_messages.c.message_id == event_id, outbox_messages.c.message_type == ASSESSMENT_COMPLETED)
            .values(**values)
        )
        with storage_errors():
            async with self._engine.begin() as connection:
                await connection.execute(statement)
