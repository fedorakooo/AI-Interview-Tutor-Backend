import logging
from collections.abc import Callable
from datetime import datetime, timedelta

from src.domain.interfaces.messaging.event_publisher import IEventPublisher
from src.domain.interfaces.repositories.event_outbox_repository import IEventOutboxRepository

logger = logging.getLogger(__name__)

# As long as in Platform Core.
PUBLISHED_RETENTION = timedelta(days=14)


# Several instances can publish the same event at once. Core handles an event id once, so this needs no lock.
class EventDispatcher:
    def __init__(
        self,
        outbox: IEventOutboxRepository,
        publisher: IEventPublisher,
        clock: Callable[[], datetime],
        batch_size: int = 100,
    ) -> None:
        self._outbox = outbox
        self._publisher = publisher
        self._clock = clock
        self._batch_size = batch_size

    async def dispatch_once(self) -> int:
        messages = await self._outbox.list_pending(self._batch_size)
        if not messages:
            return 0
        await self._publisher.open()
        published = 0
        for message in messages:
            try:
                await self._publisher.publish(message)
            except Exception as exc:
                # An event without a queue also comes here and waits until Core has created the queue.
                error = type(exc).__name__
                logger.warning("Event was not published id=%s type=%s error=%s", message.id, message.event_type, error)
                await self._outbox.mark_failed(message.id, error)
            else:
                await self._outbox.mark_published(message.id)
                published += 1
        return published

    async def delete_old(self) -> int:
        return await self._outbox.delete_published(self._clock() - PUBLISHED_RETENTION)
