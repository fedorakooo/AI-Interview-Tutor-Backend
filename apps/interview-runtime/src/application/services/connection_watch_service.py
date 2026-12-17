import asyncio
from typing import NoReturn

from src.application.interfaces.connection_watch_service import IConnectionWatchService
from src.domain.entities.interview_connection import InterviewConnection
from src.domain.exceptions.dependency_errors import DependencyUnavailableError
from src.domain.interfaces.repositories.interview_event_repository import IInterviewEventRepository

OUTAGE_FACTOR = 10


# The new connection can belong to another instance of the service, so the database is asked again and again. This only
# closes an idle connection and frees the lock soon; the writes of a replaced connection are refused in any case.
class ConnectionWatchService(IConnectionWatchService):
    def __init__(self, event_repository: IInterviewEventRepository, interval_seconds: float) -> None:
        self._event_repository = event_repository
        self._interval_seconds = interval_seconds

    async def wait_until_refused(self, connection: InterviewConnection) -> NoReturn:
        delay = self._interval_seconds
        while True:
            await asyncio.sleep(delay)
            try:
                await self._event_repository.require_epoch(connection.session_id, connection.epoch)
                delay = self._interval_seconds
            except DependencyUnavailableError:
                delay = self._interval_seconds * OUTAGE_FACTOR
