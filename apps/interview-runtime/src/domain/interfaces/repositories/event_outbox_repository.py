from abc import ABC, abstractmethod
from collections.abc import Sequence
from datetime import datetime

from src.domain.events.core_event import CoreEvent
from src.domain.value_objects.outbox_message import OutboxMessage


class IEventOutboxRepository(ABC):
    """Persistence port for the outbox of the events that Core receives."""

    @abstractmethod
    async def add(self, events: Sequence[CoreEvent]) -> None:
        """Store events that belong to no change of a journal. A repeated event is ignored."""

    @abstractmethod
    async def list_pending(self, limit: int) -> list[OutboxMessage]:
        """Return the events that were not published yet and are due, oldest first."""

    @abstractmethod
    async def mark_published(self, message_id: int) -> None:
        """Record that an event reached the broker."""

    @abstractmethod
    async def mark_failed(self, message_id: int, error: str) -> None:
        """Count a failed attempt to publish an event and postpone the next one."""

    @abstractmethod
    async def delete_published(self, before: datetime) -> int:
        """Delete the messages that were published before the given time and return their number."""
