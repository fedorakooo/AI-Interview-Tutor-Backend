from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncEngine

from src.domain.events.core_event import CoreEvent
from src.domain.interfaces.repositories.event_outbox_repository import IEventOutboxRepository
from src.domain.value_objects.outbox_message import OutboxMessage
from src.infrastructure.mappers.outbox_message_row_mapper import EVENTS_EXCHANGE, OutboxMessageRowMapper
from src.infrastructure.postgres.errors import storage_errors
from src.infrastructure.postgres.outbox_schedule import NEXT_ATTEMPT_AT
from src.infrastructure.postgres.statements import insert_messages
from src.infrastructure.postgres.tables import outbox_messages


class EventOutboxRepository(IEventOutboxRepository):
    def __init__(self, engine: AsyncEngine, message_mapper: OutboxMessageRowMapper) -> None:
        self._engine = engine
        self._message_mapper = message_mapper

    async def add(self, events: Sequence[CoreEvent]) -> None:
        if not events:
            return
        with storage_errors():
            async with self._engine.begin() as connection:
                await connection.execute(insert_messages(self._message_mapper, events))

    async def list_pending(self, limit: int) -> list[OutboxMessage]:
        query = (
            select(outbox_messages.c.id, outbox_messages.c.message_type, outbox_messages.c.body)
            .where(
                outbox_messages.c.published_at.is_(None),
                outbox_messages.c.next_attempt_at <= func.now(),
                outbox_messages.c.exchange == EVENTS_EXCHANGE,
            )
            .order_by(outbox_messages.c.id)
            .limit(limit)
        )
        with storage_errors():
            async with self._engine.connect() as connection:
                rows = (await connection.execute(query)).all()
        return [OutboxMessage(id=row.id, event_type=row.message_type, body=row.body) for row in rows]

    async def mark_published(self, message_id: int) -> None:
        await self._update(message_id, published_at=func.now())

    async def mark_failed(self, message_id: int, error: str) -> None:
        await self._update(
            message_id,
            attempts=outbox_messages.c.attempts + 1,
            last_error=error[:128],
            next_attempt_at=NEXT_ATTEMPT_AT,
        )

    async def delete_published(self, before: datetime) -> int:
        with storage_errors():
            async with self._engine.begin() as connection:
                result = await connection.execute(
                    delete(outbox_messages).where(outbox_messages.c.published_at < before)
                )
        return result.rowcount

    async def _update(self, message_id: int, **values: object) -> None:
        with storage_errors():
            async with self._engine.begin() as connection:
                await connection.execute(
                    update(outbox_messages).where(outbox_messages.c.id == message_id).values(**values)
                )
