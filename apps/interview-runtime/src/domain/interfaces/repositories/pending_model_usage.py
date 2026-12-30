from abc import ABC, abstractmethod
from collections.abc import Sequence

from src.domain.events.model_usage_recorded import ModelUsageRecorded


class IPendingModelUsage(ABC):
    """Keep usage across restarts when the event outbox cannot accept it."""

    @abstractmethod
    async def save(self, events: Sequence[ModelUsageRecorded]) -> None:
        """Store events by their original ids, independently of PostgreSQL."""

    @abstractmethod
    async def read(self, limit: int) -> list[ModelUsageRecorded]:
        """Return at most limit events without removing them."""

    @abstractmethod
    async def remove(self, events: Sequence[ModelUsageRecorded]) -> None:
        """Forget events already committed to the outbox."""
