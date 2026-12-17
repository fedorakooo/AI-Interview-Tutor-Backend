from abc import ABC, abstractmethod
from uuid import UUID

from shared_models.assessment import ErasureResult


class IDataErasureService(ABC):
    """Use case of erasing the interview data of a session."""

    @abstractmethod
    async def erase(self, session_id: UUID) -> ErasureResult:
        """Delete every record of a session in this service and report the deleted counts."""
