from abc import ABC, abstractmethod
from uuid import UUID

from src.application.dtos.erasure_result import ErasureResult


class IDataErasureService(ABC):
    """Use case of erasing the interview data of a session."""

    @abstractmethod
    async def erase(self, session_id: UUID) -> ErasureResult:
        """Delete every record of a session in this service and report the deleted counts."""

    @abstractmethod
    async def erase_cv(self, session_id: UUID) -> ErasureResult:
        """Delete only the copy of the CV. The interview and its results stay readable."""
