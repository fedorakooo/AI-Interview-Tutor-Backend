from abc import ABC, abstractmethod
from uuid import UUID

from shared_models.assessment import SessionResultView


class ISessionResultService(ABC):
    """Use case of handing the transcript and the evidence of an ended session to Platform Core."""

    @abstractmethod
    async def get(self, session_id: UUID) -> SessionResultView:
        """Return the result, or raise for an unknown, erased or foreign session and for one that has not ended."""
