from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from src.app.storage import Storage
from src.domain.entities.assessment import Assessment
from src.domain.entities.feedback_entry import FeedbackEntry
from src.domain.entities.review_entry import ReviewEntry
from src.domain.enums.pause_reason import PauseReason
from src.domain.enums.verdict import Verdict
from src.domain.events.assessment_completed import AssessmentCompleted
from src.domain.events.candidate_message import CandidateMessage
from src.domain.events.hint_given import HintGiven
from src.domain.events.hint_reused import HintReused
from src.domain.events.interviewer_message import InterviewerMessage
from src.domain.events.session_abandoned import SessionAbandoned
from src.domain.events.session_event import SessionEvent
from src.domain.events.session_failed import SessionFailed
from src.domain.events.session_paused import SessionPaused

from tests.fakes.builders import build_assessment, build_events

NOW = datetime(2026, 12, 1, 9, 30, 15, 123456, tzinfo=UTC)


def completed_journal(session_id: UUID) -> list[SessionEvent]:
    return [
        replace(event, session_id=session_id, event_id=uuid4(), occurred_at=NOW + timedelta(seconds=number))
        for number, event in enumerate(build_events())
    ]


def journal(session_id: UUID) -> list[SessionEvent]:
    """Build a journal with every type of event."""
    events = completed_journal(session_id)
    hint_id = uuid4()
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
            event_id=hint_id,
            session_id=session_id,
            seq=last_seq + 3,
            occurred_at=NOW,
            turn_id=uuid4(),
            question_seq=question_seq,
            text="Start with the query plan",
        ),
        HintReused(
            event_id=uuid4(), session_id=session_id, seq=last_seq + 4, occurred_at=NOW, turn_id=uuid4(), hint_id=hint_id
        ),
        CandidateMessage(
            event_id=uuid4(),
            session_id=session_id,
            seq=last_seq + 5,
            occurred_at=NOW,
            turn_id=uuid4(),
            text="I don't know, next question",
            is_skipped=True,
        ),
        SessionAbandoned(event_id=uuid4(), session_id=session_id, seq=last_seq + 6, occurred_at=NOW),
    ]
    return [replace(event, occurred_at=NOW + timedelta(seconds=number)) for number, event in enumerate(events)]


async def write(storage: Storage, *events: SessionEvent) -> None:
    """Store the events of one session one after another, as a new connection."""
    session_id = events[0].session_id
    epoch = await storage.events.claim_epoch(session_id)
    for event in events:
        await storage.events.append_many(session_id, epoch, [event])


async def send(storage: Storage, *messages: AssessmentCompleted) -> None:
    """Put messages into the outbox one after another, as a new connection of some session."""
    session_id = uuid4()
    epoch = await storage.events.claim_epoch(session_id)
    for message in messages:
        await storage.events.append_many(session_id, epoch, [], [message])


def report(session_id: UUID) -> Assessment:
    return replace(build_assessment(), session_id=session_id)


def review(comment: str, minute: int = 0) -> ReviewEntry:
    return ReviewEntry(
        review_id=uuid4(),
        author_id=uuid4(),
        created_at=NOW + timedelta(minutes=minute),
        comment=comment,
        manual_verdict=Verdict.ADEQUATE,
    )


def feedback(session_id: UUID, version: int) -> FeedbackEntry:
    return FeedbackEntry(
        session_id=session_id,
        version=version,
        text=f"Text {version}",
        source="edited",
        created_at=NOW,
        editor_id=uuid4(),
    )


def completion(minute: int = 0) -> AssessmentCompleted:
    session_id = uuid4()
    return AssessmentCompleted(
        event_id=uuid4(),
        occurred_at=NOW + timedelta(minutes=minute),
        correlation_id=uuid4(),
        session_id=session_id,
        source_reference={key: str(uuid4()) for key in ("organization_id", "vacancy_id", "invitation_id")},
        report_reference=f"interview-report:{session_id}",
    )
