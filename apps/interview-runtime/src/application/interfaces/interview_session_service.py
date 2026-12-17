from abc import ABC, abstractmethod
from collections.abc import AsyncGenerator
from uuid import UUID

from src.application.dtos.session_finished import SessionFinished
from src.application.dtos.session_output import SessionOutput
from src.application.dtos.transcript_entry import TranscriptEntry
from src.domain.entities.interview_connection import InterviewConnection


class IInterviewSessionService(ABC):
    """Use cases of one live candidate interview session."""

    @abstractmethod
    async def open_connection(self, token: str) -> InterviewConnection:
        """Verify the connection token and load the session context into a connection."""

    @abstractmethod
    async def register_connection(self, connection: InterviewConnection) -> InterviewConnection:
        """Make the connection the only one that may write to the session and return it with its epoch."""

    @abstractmethod
    async def transcript(
        self, connection: InterviewConnection, last_event_id: UUID | None
    ) -> list[TranscriptEntry | SessionFinished]:
        """Return the visible transcript entries that follow the last event the client already has."""

    @abstractmethod
    def open_session(
        self, connection: InterviewConnection, last_event_id: UUID | None
    ) -> AsyncGenerator[SessionOutput, None]:
        """Start or resume the session and stream what follows the last event sent to the client."""

    @abstractmethod
    def answer(self, connection: InterviewConnection, turn_id: UUID, text: str) -> AsyncGenerator[SessionOutput, None]:
        """Record a candidate answer and stream the interviewer reply."""

    @abstractmethod
    async def pause(self, connection: InterviewConnection) -> None:
        """Pause the session unless a newer connection has replaced this one."""
