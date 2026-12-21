from abc import ABC, abstractmethod
from datetime import datetime
from uuid import UUID

from src.domain.value_objects.inactive_session import InactiveSession
from src.domain.value_objects.reply_failures import ReplyFailures


class ISessionActivityRepository(ABC):
    """Persistence port for the state of a session that is found without reading its journal."""

    @abstractmethod
    async def record_reply_failure(self, session_id: UUID, epoch: int, at: datetime) -> ReplyFailures:
        """Count a failed attempt to reply, rejecting an old epoch, and return the attempts since the last reply."""

    @abstractmethod
    async def list_inactive(self, before: datetime, limit: int) -> list[UUID]:
        """Return the open sessions of Core with an answer and without any activity since the given time."""

    @abstractmethod
    async def claim_inactive(self, session_id: UUID, before: datetime) -> InactiveSession | None:
        """Become the only writer of the session, or return None when it is no longer inactive."""
