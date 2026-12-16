from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel
from shared_models.messaging.envelope import EventEnvelope
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from platform_core.platform.messaging.interfaces import IOutbox
from platform_core.platform.messaging.models import OutboxMessageORM

EVENTS_EXCHANGE = "platform.events"
# The default exchange delivers to the queue that is named in the routing key.
TASKS_EXCHANGE = ""


class SqlAlchemyOutbox(IOutbox):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add_event(self, event: EventEnvelope[Any]) -> None:
        await self._add(EVENTS_EXCHANGE, event.event_type, event.event_type, event, event.event_id)

    async def add_task(
        self, queue: str, task: BaseModel, message_id: UUID, *, secret_expires_at: datetime | None = None
    ) -> None:
        await self._add(TASKS_EXCHANGE, queue, type(task).__name__, task, message_id, secret_expires_at)

    async def _add(
        self,
        exchange: str,
        routing_key: str,
        message_type: str,
        body: BaseModel,
        message_id: UUID,
        secret_expires_at: datetime | None = None,
    ) -> None:
        await self._session.execute(
            insert(OutboxMessageORM)
            .values(
                message_id=message_id,
                message_type=message_type,
                exchange=exchange,
                routing_key=routing_key,
                body=body.model_dump(mode="json"),
                is_sensitive=secret_expires_at is not None,
                secret_expires_at=secret_expires_at,
            )
            .on_conflict_do_nothing(constraint="uq_outbox_messages_destination_message")
        )
