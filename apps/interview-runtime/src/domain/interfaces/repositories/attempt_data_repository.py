from abc import ABC, abstractmethod
from uuid import UUID


class IAttemptDataRepository(ABC):
    """Persistence port for removing all interview data of an attempt."""

    @abstractmethod
    async def erase(self, attempt_id: UUID) -> dict[str, int]:
        """Delete every stored record of an attempt and return the deleted counts by kind."""
