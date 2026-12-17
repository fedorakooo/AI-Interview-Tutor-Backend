from abc import ABC, abstractmethod
from uuid import UUID

from src.domain.events.assessment_completed import AssessmentCompleted


class ICompletionOutboxRepository(ABC):
    """Persistence port for the outbox of assessment completion events."""

    @abstractmethod
    async def enqueue(self, event: AssessmentCompleted) -> None:
        """Store a completion event durably, ignoring a repeat of the same event."""

    @abstractmethod
    async def list_pending(self, limit: int) -> list[AssessmentCompleted]:
        """Return completion events that were not published yet and are due, oldest first."""

    @abstractmethod
    async def mark_published(self, event_id: UUID) -> None:
        """Record that a completion event reached the broker."""

    @abstractmethod
    async def mark_failed(self, event_id: UUID, error: str) -> None:
        """Count a failed attempt to publish a completion event and postpone the next one."""
