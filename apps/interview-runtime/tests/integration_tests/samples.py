from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from src.app.storage import Storage
from src.domain.enums.pause_reason import PauseReason
from src.domain.events.candidate_message import CandidateMessage
from src.domain.events.core_event import CoreEvent
from src.domain.events.hint_given import HintGiven
from src.domain.events.interview_completed import InterviewCompleted
from src.domain.events.interviewer_message import InterviewerMessage
from src.domain.events.session_abandoned import SessionAbandoned
from src.domain.events.session_event import SessionEvent
from src.domain.events.session_failed import SessionFailed
from src.domain.events.session_paused import SessionPaused

from tests.fakes.builders import build_events

NOW = datetime(2026, 12, 1, 9, 30, 15, 123456, tzinfo=UTC)


def journal(session_id: UUID) -> list[SessionEvent]:
    """Build a journal with every type of event."""
    events: list[SessionEvent] = [replace(event, session_id=session_id) for event in build_events()]
    last_seq = events[-1].seq
    question_seq = next(event.seq for event in events if isinstance(event, InterviewerMessage))
    events += [
        SessionPaused(
            event_id=uuid4(), session_id=session_id, seq=last_seq + 1, occurred_at=NOW, reason=PauseReason.DISCONNECT
        ),
        SessionFailed(
            event_id=uuid4(), session_id=session_id, seq=last_seq + 2, occurred_at=NOW, error_code="engine_unavailable"
        ),
        HintGiven(
            event_id=uuid4(),
            session_id=session_id,
            seq=last_seq + 3,
            occurred_at=NOW,
            turn_id=uuid4(),
            question_seq=question_seq,
            text="Start with the query plan",
        ),
        CandidateMessage(
            event_id=uuid4(),
            session_id=session_id,
            seq=last_seq + 4,
            occurred_at=NOW,
            turn_id=uuid4(),
            text="I don't know, next question",
            is_skipped=True,
        ),
        SessionAbandoned(event_id=uuid4(), session_id=session_id, seq=last_seq + 5, occurred_at=NOW),
    ]
    return [
        replace(event, event_id=uuid4(), occurred_at=NOW + timedelta(seconds=number))
        for number, event in enumerate(events)
    ]


async def write(storage: Storage, *events: SessionEvent) -> None:
    """Store the events of one session one after another, as a new connection."""
    session_id = events[0].session_id
    epoch = await storage.events.claim_epoch(session_id)
    for event in events:
        await storage.events.append_many(session_id, epoch, [event])


async def send(storage: Storage, *messages: CoreEvent) -> None:
    """Put messages into the outbox one after another, as a new connection of some session."""
    session_id = uuid4()
    epoch = await storage.events.claim_epoch(session_id)
    for message in messages:
        await storage.events.append_many(session_id, epoch, [], [message])


def completion(minute: int = 0) -> CoreEvent:
    return InterviewCompleted(
        event_id=uuid4(),
        occurred_at=NOW + timedelta(minutes=minute),
        correlation_id=uuid4(),
        workspace_id=uuid4(),
        session_id=uuid4(),
        has_answers=True,
    )


async def pending(storage: Storage) -> list[UUID]:
    return [UUID(message.body["event_id"]) for message in await storage.event_outbox.list_pending(10)]
