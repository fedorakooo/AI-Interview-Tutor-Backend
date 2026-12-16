from abc import ABC, abstractmethod
from collections.abc import AsyncGenerator

from src.domain.value_objects.interviewer_request import InterviewerRequest


class IInterviewerAgent(ABC):
    """LLM port for streaming interviewer messages."""

    @abstractmethod
    def stream_message(self, request: InterviewerRequest) -> AsyncGenerator[str, None]:
        """Stream the next interviewer message as text deltas. Close the stream when it is not read to the end."""
