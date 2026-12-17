from abc import ABC, abstractmethod
from uuid import UUID

from src.domain.value_objects.interview_context import InterviewContext


class IInterviewContextClient(ABC):
    """Port for reading the trusted interview context from the source that created the session."""

    @abstractmethod
    async def get_context(self, session_id: UUID) -> InterviewContext:
        """Fetch the context of one session or raise when the source does not allow the interview."""
