from abc import ABC, abstractmethod
from collections.abc import AsyncGenerator
from uuid import UUID

from src.application.dtos.session_output import SessionOutput
from src.domain.entities.interview_connection import InterviewConnection


class IInterviewCommandService(ABC):
    """Use cases of the buttons that a candidate has next to the answer field."""

    @abstractmethod
    def request_hint(self, connection: InterviewConnection, turn_id: UUID) -> AsyncGenerator[SessionOutput, None]:
        """Give one hint for the open question, the same one for every repeated request."""

    @abstractmethod
    def skip_question(self, connection: InterviewConnection, turn_id: UUID) -> AsyncGenerator[SessionOutput, None]:
        """Record that the candidate does not know the answer and stream the interviewer reply."""

    @abstractmethod
    def end_session(self, connection: InterviewConnection) -> AsyncGenerator[SessionOutput, None]:
        """Complete the interview at the request of the candidate. A repeated request returns the stored end."""
