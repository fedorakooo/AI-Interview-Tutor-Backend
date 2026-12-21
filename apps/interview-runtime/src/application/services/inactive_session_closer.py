import logging
from collections.abc import Callable
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from src.application.services.reply_failure_handler import INTERVIEWER_UNAVAILABLE
from src.domain.events.core_event import CoreEvent
from src.domain.events.session_abandoned import SessionAbandoned
from src.domain.events.session_event import SessionEvent
from src.domain.events.session_failed import SessionFailed
from src.domain.exceptions.session_errors import InconsistentJournalError, SessionErasedError, SessionReplacedError
from src.domain.interfaces.repositories.interview_event_repository import IInterviewEventRepository
from src.domain.interfaces.repositories.session_activity_repository import ISessionActivityRepository
from src.domain.services.core_event_builder import CoreEventBuilder
from src.domain.services.journal_folder import TERMINAL_STATUSES, JournalFolder

logger = logging.getLogger(__name__)

INACTIVITY_LIMIT = timedelta(hours=24)


# It works like a new connection: it takes the epoch, so of several instances and a returning candidate only the last
# one can write. Core ends the sessions without an answer itself.
class InactiveSessionCloser:
    def __init__(
        self,
        event_repository: IInterviewEventRepository,
        activity_repository: ISessionActivityRepository,
        clock: Callable[[], datetime],
        batch_size: int = 100,
    ) -> None:
        self._event_repository = event_repository
        self._activity_repository = activity_repository
        self._clock = clock
        self._batch_size = batch_size

    async def close_once(self) -> int:
        before = self._clock() - INACTIVITY_LIMIT
        closed = 0
        for session_id in await self._activity_repository.list_inactive(before, self._batch_size):
            try:
                closed += await self._close(session_id, before)
            except (SessionReplacedError, SessionErasedError):
                continue
            except Exception:
                # One broken session must not keep the others open.
                logger.exception("Closing the inactive session %s failed", session_id)
        return closed

    async def _close(self, session_id: UUID, before: datetime) -> bool:
        session = await self._activity_repository.claim_inactive(session_id, before)
        if session is None:
            return False
        events = await self._event_repository.list_events(session_id)
        state = JournalFolder.fold(events)
        if state.status in TERMINAL_STATUSES:
            # A process of the previous version ended it without a mark in its row. This postpones the next look.
            await self._event_repository.append_many(session_id, session.epoch, [])
            return False
        context = JournalFolder.stored_context(events)
        if context is None:
            raise InconsistentJournalError("A session of Core has no context in its journal")

        now, seq = self._clock(), state.last_seq + 1
        ended: SessionEvent
        messages: list[CoreEvent]
        if session.is_waiting_for_reply:
            ended = SessionFailed(
                event_id=uuid4(),
                session_id=session_id,
                seq=seq,
                occurred_at=now,
                error_code=INTERVIEWER_UNAVAILABLE,
            )
            messages = CoreEventBuilder.failed(context, now, INTERVIEWER_UNAVAILABLE)
        else:
            ended = SessionAbandoned(event_id=uuid4(), session_id=session_id, seq=seq, occurred_at=now)
            messages = CoreEventBuilder.abandoned(context, now)
        await self._event_repository.append_many(session_id, session.epoch, [ended], messages)
        logger.info("Inactive session %s ended as %s", session_id, type(ended).__name__)
        return True
