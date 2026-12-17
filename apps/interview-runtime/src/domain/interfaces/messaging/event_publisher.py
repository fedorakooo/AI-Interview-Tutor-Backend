from abc import ABC, abstractmethod

from src.domain.value_objects.outbox_message import OutboxMessage


class IEventPublisher(ABC):
    """Outbound messaging port for the events that Core receives."""

    @abstractmethod
    async def open(self) -> None:
        """Connect to the broker or raise, so that an outage is not counted as a failure of every event."""

    @abstractmethod
    async def publish(self, message: OutboxMessage) -> None:
        """Publish an event and raise when no queue has received it."""

    @abstractmethod
    async def close(self) -> None:
        """Release the broker connection."""
