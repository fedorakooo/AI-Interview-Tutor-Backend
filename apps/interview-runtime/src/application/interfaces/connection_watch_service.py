from abc import ABC, abstractmethod
from typing import NoReturn

from src.domain.entities.interview_connection import InterviewConnection


class IConnectionWatchService(ABC):
    """Use case of noticing that a live connection has lost its session."""

    @abstractmethod
    async def wait_until_refused(self, connection: InterviewConnection) -> NoReturn:
        """Wait until the connection may no longer write to the session and raise the reason."""
