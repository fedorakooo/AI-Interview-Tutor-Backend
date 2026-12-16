from abc import ABC, abstractmethod
from uuid import UUID


class ISessionPresence(ABC):
    """Port for tracking the latest live connection of an interview session."""

    @abstractmethod
    async def claim(self, session_id: UUID) -> str:
        """Register a new live connection of a session and return its token."""

    @abstractmethod
    async def release(self, session_id: UUID, token: str) -> bool:
        """Release the connection and report whether it was still the latest one."""
