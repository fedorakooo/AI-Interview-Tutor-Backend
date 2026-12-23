"""What Core does with the messages of Interview Runtime. They come in any order and more than once."""

import contextlib
import logging
from collections.abc import Awaitable, Callable
from uuid import UUID

from shared_models.messaging.delayed_retry import RejectedMessageError
from shared_models.messaging.envelope import EventEnvelope
from shared_models.messaging.interview_events import (
    InterviewAbandoned,
    InterviewAbandonedPayload,
    InterviewCompleted,
    InterviewCompletedPayload,
    InterviewFailed,
    InterviewFailedPayload,
    InterviewStarted,
    InterviewStartedPayload,
    ModelUsageRecorded,
    ModelUsageRecordedPayload,
)

from platform_core.billing.public import IInterviewUsage, ModelUsage, Reservation, ReservationNotFoundError
from platform_core.identity.public import get_account
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.platform.messaging.consumer import EventHandler, Subscription
from platform_core.training.application.events import InterviewSessionEnded, InterviewSessionEndedPayload
from platform_core.training.application.interfaces import ITrainingUnitOfWork, Session
from platform_core.training.domain.session import SessionOutcome, SessionStatus

logger = logging.getLogger(__name__)


class SessionEvents:
    """Every handler locks the account, if it needs it, then the session and then the rows of Billing.

    A session can be missing when its workspace was deleted. Its late messages change nothing.
    """

    def __init__(self, join: Callable[[SqlAlchemyUnitOfWork], ITrainingUnitOfWork], usage: IInterviewUsage) -> None:
        self._join = join
        self._usage = usage

    def subscription(self, queue: str) -> Subscription:
        return Subscription(
            queue,
            (
                EventHandler("interview.started", InterviewStarted, self.record_start),
                EventHandler("interview.completed", InterviewCompleted, self.record_completion),
                EventHandler("interview.abandoned", InterviewAbandoned, self.record_abandonment),
                EventHandler("interview.failed", InterviewFailed, self.record_failure),
                EventHandler("model_usage.recorded", ModelUsageRecorded, self.record_model_usage),
            ),
        )

    async def record_start(self, event: EventEnvelope[InterviewStartedPayload], uow: SqlAlchemyUnitOfWork) -> None:
        """Charge the interview by the time of the first answer, also when the session has expired or ended since."""
        training, session_id = self._join(uow), event.payload.session_id
        found = await training.sessions.get(session_id)
        if found is not None and found.user_id is not None:
            # A new session of the same person waits, so an expired one cannot become active next to it.
            await get_account(found.user_id, uow, for_update=True)
        session = await training.sessions.get(session_id, for_update=True)
        if session is None:
            # The person may have deleted an interview that Core took for expired. It still counts as used.
            _log_unknown(event.event_type, session_id)
            with contextlib.suppress(ReservationNotFoundError):
                await self._usage.settle(session_id, uow, started_at=event.occurred_at)
            return
        active_id = None
        if session.user_id is not None:
            active_id = await training.sessions.get_active_id(session.workspace_id, session.user_id)
        if session.start(event.occurred_at, has_other_active=active_id not in (None, session_id)):
            await training.sessions.save(session)
        await _with_reservation(session_id, self._usage.settle(session_id, uow, started_at=event.occurred_at))

    async def record_completion(
        self, event: EventEnvelope[InterviewCompletedPayload], uow: SqlAlchemyUnitOfWork
    ) -> None:
        session_id = event.payload.session_id
        is_known = await self._finish(event, session_id, SessionStatus.COMPLETED, uow)
        if is_known and not event.payload.has_answers:
            await _with_reservation(session_id, self._usage.release(session_id, uow))

    async def record_abandonment(
        self, event: EventEnvelope[InterviewAbandonedPayload], uow: SqlAlchemyUnitOfWork
    ) -> None:
        """The interview stays charged, because the person left it."""
        await self._finish(event, event.payload.session_id, SessionStatus.ABANDONED, uow)

    async def record_failure(self, event: EventEnvelope[InterviewFailedPayload], uow: SqlAlchemyUnitOfWork) -> None:
        """A refund is final, so a start that comes later is not charged."""
        session_id = event.payload.session_id
        if await self._finish(event, session_id, SessionStatus.FAILED, uow):
            logger.error("Interview failed session_id=%s error_code=%s", session_id, event.payload.error_code)
            await _with_reservation(session_id, self._usage.refund(session_id, uow))

    async def record_model_usage(
        self, event: EventEnvelope[ModelUsageRecordedPayload], uow: SqlAlchemyUnitOfWork
    ) -> None:
        payload = event.payload
        if event.workspace_id is None:
            raise RejectedMessageError("workspace_missing")
        await self._usage.record_model_usage(
            ModelUsage(
                usage_id=event.event_id,
                workspace_id=event.workspace_id,
                provider=payload.provider,
                model=payload.model,
                input_tokens=payload.input_tokens,
                output_tokens=payload.output_tokens,
                occurred_at=event.occurred_at,
                operation_id=payload.session_id,
            ),
            uow,
        )

    async def _finish[PayloadT](
        self, event: EventEnvelope[PayloadT], session_id: UUID, outcome: SessionOutcome, uow: SqlAlchemyUnitOfWork
    ) -> bool:
        """Return False for an unknown session."""
        training = self._join(uow)
        session = await training.sessions.get(session_id, for_update=True)
        if session is None:
            _log_unknown(event.event_type, session_id)
            return False
        if session.finish(outcome, event.occurred_at):
            await training.sessions.save(session)
            await training.outbox.add_event(_to_event(session))
            logger.info("Interview session ended session_id=%s status=%s", session_id, outcome)
        return True


def _to_event(session: Session) -> InterviewSessionEnded:
    source = session.source
    return InterviewSessionEnded(
        workspace_id=session.workspace_id,
        payload=InterviewSessionEndedPayload(
            session_id=session.id,
            status=session.status,
            source_kind=source.kind if source else None,
            source_id=source.id if source else None,
        ),
    )


async def _with_reservation(session_id: UUID, change: Awaitable[Reservation]) -> None:
    try:
        await change
    except ReservationNotFoundError:
        # A repeat would not find it either, and the state of the session is still worth storing.
        logger.error("Interview session has no reservation session_id=%s", session_id)


def _log_unknown(event_type: str, session_id: UUID) -> None:
    logger.warning("Message about an unknown interview session type=%s session_id=%s", event_type, session_id)
