from abc import ABC, abstractmethod
from collections.abc import Sequence
from uuid import UUID

from src.domain.events.outbound_event import OutboundEvent
from src.domain.events.session_event import SessionEvent


class IInterviewEventRepository(ABC):
    """Persistence port for the append-only interview session journal."""

    @abstractmethod
    async def claim_epoch(self, session_id: UUID) -> int:
        """Make a new connection the only writer of the session and return its epoch, or raise for an erased session."""

    @abstractmethod
    async def require_epoch(self, session_id: UUID, epoch: int) -> None:
        """Raise when the connection with this epoch was replaced or the session was erased."""

    @abstractmethod
    async def append_many(
        self, session_id: UUID, epoch: int, events: Sequence[SessionEvent], messages: Sequence[OutboundEvent] = ()
    ) -> None:
        """Store events and outgoing messages together, rejecting an old epoch and a duplicate sequence number."""

    @abstractmethod
    async def list_events(self, session_id: UUID) -> list[SessionEvent]:
        """Return all events of a session ordered by sequence number."""
