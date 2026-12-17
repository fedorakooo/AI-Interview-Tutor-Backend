import logging
from collections.abc import Callable
from datetime import datetime, timedelta
from uuid import uuid4

from src.domain.entities.interview_connection import InterviewConnection
from src.domain.events.session_event import SessionEvent
from src.domain.events.session_failed import SessionFailed
from src.domain.exceptions.session_errors import SessionFailedError
from src.domain.interfaces.repositories.interview_event_repository import IInterviewEventRepository
from src.domain.interfaces.repositories.session_activity_repository import ISessionActivityRepository
from src.domain.services.core_event_builder import CoreEventBuilder

logger = logging.getLogger(__name__)

INTERVIEWER_UNAVAILABLE = "interviewer_unavailable"
# One attempt already includes the retries of the provider client and every fallback model.
MAX_FAILED_REPLIES = 3
# A short outage must not end an interview, even when the candidate repeats the turn quickly.
MIN_FAILURE_PERIOD = timedelta(minutes=5)


# A session fails only here and, when the candidate left after a failed reply, in InactiveSessionCloser. A lost
# connection, a takeover, an evaluation without a result and an outage of a storage never end it.
class ReplyFailureHandler:
    def __init__(
        self,
        event_repository: IInterviewEventRepository,
        activity_repository: ISessionActivityRepository,
        clock: Callable[[], datetime],
    ) -> None:
        self._event_repository = event_repository
        self._activity_repository = activity_repository
        self._clock = clock

    async def register(self, connection: InterviewConnection, events: list[SessionEvent]) -> None:
        """Count a reply that the interviewer could not write, and end the session when no further attempt helps."""
        if not connection.context.is_reported_to_core:
            return
        session_id, now = connection.session_id, self._clock()
        failures = await self._activity_repository.record_reply_failure(session_id, connection.epoch, now)
        if failures.count < MAX_FAILED_REPLIES or now - failures.since < MIN_FAILURE_PERIOD:
            return
        failed = SessionFailed(
            event_id=uuid4(),
            session_id=session_id,
            seq=events[-1].seq + 1,
            occurred_at=now,
            error_code=INTERVIEWER_UNAVAILABLE,
        )
        await self._event_repository.append_many(
            session_id,
            connection.epoch,
            [failed],
            CoreEventBuilder.failed(connection.context, now, INTERVIEWER_UNAVAILABLE),
        )
        events.append(failed)
        logger.error("Interview session %s failed after %s attempts to reply", session_id, failures.count)
        raise SessionFailedError()
