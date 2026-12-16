from uuid import UUID

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from platform_core.platform.messaging.models import InboxMessageORM


class Inbox:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def register(self, consumer: str, event_id: UUID, event_type: str) -> bool:
        """Return False when the consumer has processed the event. A parallel delivery waits for the first one."""
        statement = (
            insert(InboxMessageORM)
            .values(consumer=consumer, event_id=event_id, event_type=event_type)
            .on_conflict_do_nothing()
            .returning(InboxMessageORM.event_id)
        )
        return (await self._session.execute(statement)).scalar_one_or_none() is not None
