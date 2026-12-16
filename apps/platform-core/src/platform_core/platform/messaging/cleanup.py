from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from platform_core.platform.messaging.models import OutboxMessageORM

PUBLISHED_RETENTION = timedelta(days=14)


class OutboxCleanup:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession], batch_size: int = 1000) -> None:
        self._session_factory = session_factory
        self._batch_size = batch_size

    async def delete_old(self) -> bool:
        """Delete one batch of messages that were published long ago and tell whether more may be left."""
        old = (
            select(OutboxMessageORM.id)
            .where(OutboxMessageORM.published_at < datetime.now(UTC) - PUBLISHED_RETENTION)
            .limit(self._batch_size)
            .with_for_update(skip_locked=True)
        )
        async with self._session_factory.begin() as session:
            deleted = await session.scalars(
                delete(OutboxMessageORM).where(OutboxMessageORM.id.in_(old)).returning(OutboxMessageORM.id)
            )
            return len(deleted.all()) == self._batch_size
