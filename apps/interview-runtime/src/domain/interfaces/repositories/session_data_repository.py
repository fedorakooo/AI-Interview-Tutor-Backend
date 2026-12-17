from abc import ABC, abstractmethod
from uuid import UUID


class ISessionDataRepository(ABC):
    """Persistence port for removing all interview data of a session."""

    @abstractmethod
    async def erase(self, session_id: UUID) -> dict[str, int]:
        """Delete every stored record of a session and return the deleted counts by kind."""
