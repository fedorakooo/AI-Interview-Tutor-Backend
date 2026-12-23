from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from uuid import UUID

from src.domain.entities.assessment import Assessment
from src.domain.entities.feedback_entry import FeedbackEntry
from src.domain.entities.review_entry import ReviewEntry
from src.domain.events.assessment_completed import AssessmentCompleted
from src.domain.events.candidate_message import CandidateMessage
from src.domain.events.core_event import CoreEvent
from src.domain.events.interviewer_message import InterviewerMessage
from src.domain.events.outbound_event import OutboundEvent
from src.domain.events.session_abandoned import SessionAbandoned
from src.domain.events.session_completed import SessionCompleted
from src.domain.events.session_event import SessionEvent
from src.domain.events.session_failed import SessionFailed
from src.domain.events.session_started import SessionStarted
from src.domain.exceptions.dependency_errors import DependencyUnavailableError
from src.domain.exceptions.session_errors import EventSeqConflictError, SessionErasedError, SessionReplacedError
from src.domain.interfaces.repositories.assessment_repository import IAssessmentRepository
from src.domain.interfaces.repositories.candidate_cv_repository import ICandidateCvRepository
from src.domain.interfaces.repositories.completion_outbox_repository import ICompletionOutboxRepository
from src.domain.interfaces.repositories.event_outbox_repository import IEventOutboxRepository
from src.domain.interfaces.repositories.feedback_repository import IFeedbackRepository
from src.domain.interfaces.repositories.interview_event_repository import IInterviewEventRepository
from src.domain.interfaces.repositories.session_activity_repository import ISessionActivityRepository
from src.domain.interfaces.repositories.session_data_repository import ISessionDataRepository
from src.domain.value_objects.candidate_cv import CandidateCv
from src.domain.value_objects.inactive_session import InactiveSession
from src.domain.value_objects.outbox_message import OutboxMessage
from src.domain.value_objects.reply_failures import ReplyFailures
from src.infrastructure.mappers.core_event_mapper import CoreEventMapper


@dataclass
class SessionRow:
    updated_at: datetime
    workspace_id: UUID | None = None
    first_answer_at: datetime | None = None
    finished_at: datetime | None = None
    reply_failures: int = 0
    failing_since: datetime | None = None


class InMemoryInterviewEventRepository(IInterviewEventRepository):
    def __init__(
        self,
        outbox: "InMemoryCompletionOutboxRepository",
        event_outbox: "InMemoryEventOutboxRepository",
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.events: dict[UUID, list[SessionEvent]] = {}
        self.epochs: dict[UUID, int] = {}
        self.erased: set[UUID] = set()
        self.unavailable = False
        self.rows: dict[UUID, SessionRow] = {}
        self._outbox = outbox
        self._event_outbox = event_outbox
        self._clock = clock

    async def claim_epoch(self, session_id: UUID) -> int:
        if self.unavailable:
            raise DependencyUnavailableError()
        if session_id in self.erased:
            raise SessionErasedError()
        self.epochs[session_id] = self.epochs.get(session_id, 0) + 1
        self.touch(session_id)
        return self.epochs[session_id]

    async def require_epoch(self, session_id: UUID, epoch: int) -> None:
        if self.unavailable:
            raise DependencyUnavailableError()
        if session_id in self.erased:
            raise SessionErasedError()
        if self.epochs.get(session_id) != epoch:
            raise SessionReplacedError()

    async def append_many(
        self, session_id: UUID, epoch: int, events: Sequence[SessionEvent], messages: Sequence[OutboundEvent] = ()
    ) -> None:
        await self.require_epoch(session_id, epoch)
        stored = list(self.events.get(session_id, []))
        # As in the databases, an event id is unique over all sessions and has the same error.
        event_ids = {existing.event_id for journal in self.events.values() for existing in journal}
        for event in events:
            if event.event_id in event_ids or any(existing.seq == event.seq for existing in stored):
                raise EventSeqConflictError()
            event_ids.add(event.event_id)
            stored.append(event)
        self._outbox.add([message for message in messages if isinstance(message, AssessmentCompleted)])
        await self._event_outbox.add([message for message in messages if not isinstance(message, AssessmentCompleted)])
        row = self.touch(session_id)
        for event in events:
            self._update(row, event)
        if events:
            self.events[session_id] = stored

    def touch(self, session_id: UUID) -> SessionRow:
        row = self.rows.setdefault(session_id, SessionRow(self._clock()))
        row.updated_at = self._clock()
        return row

    @staticmethod
    def _update(row: SessionRow, event: SessionEvent) -> None:
        if isinstance(event, SessionStarted) and event.context is not None:
            row.workspace_id = event.context.workspace_id
        elif isinstance(event, CandidateMessage):
            row.first_answer_at = row.first_answer_at or event.occurred_at
        elif isinstance(event, InterviewerMessage):
            row.reply_failures, row.failing_since = 0, None
        elif isinstance(event, SessionCompleted | SessionFailed | SessionAbandoned):
            row.finished_at = event.occurred_at

    async def list_events(self, session_id: UUID) -> list[SessionEvent]:
        if self.unavailable:
            raise DependencyUnavailableError()
        return sorted(self.events.get(session_id, []), key=lambda event: event.seq)


class InMemorySessionActivityRepository(ISessionActivityRepository):
    def __init__(self, events: InMemoryInterviewEventRepository) -> None:
        self._events = events

    async def record_reply_failure(self, session_id: UUID, epoch: int, at: datetime) -> ReplyFailures:
        await self._events.require_epoch(session_id, epoch)
        row = self._events.touch(session_id)
        row.reply_failures += 1
        row.failing_since = row.failing_since or at
        return ReplyFailures(count=row.reply_failures, since=row.failing_since)

    async def list_inactive(self, before: datetime, limit: int) -> list[UUID]:
        self._require_available()
        inactive = [session_id for session_id in self._events.rows if self._is_inactive(session_id, before)]
        return sorted(inactive, key=lambda session_id: self._events.rows[session_id].updated_at)[:limit]

    async def claim_inactive(self, session_id: UUID, before: datetime) -> InactiveSession | None:
        self._require_available()
        if not self._is_inactive(session_id, before):
            return None
        self._events.epochs[session_id] += 1
        is_waiting = self._events.rows[session_id].failing_since is not None
        return InactiveSession(session_id, self._events.epochs[session_id], is_waiting_for_reply=is_waiting)

    def _is_inactive(self, session_id: UUID, before: datetime) -> bool:
        row = self._events.rows.get(session_id)
        return (
            row is not None
            and session_id not in self._events.erased
            and row.workspace_id is not None
            and row.first_answer_at is not None
            and row.finished_at is None
            and row.updated_at < before
        )

    def _require_available(self) -> None:
        if self._events.unavailable:
            raise DependencyUnavailableError()


class InMemoryEventOutboxRepository(IEventOutboxRepository):
    def __init__(self, clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self.events: list[CoreEvent] = []
        self.published: dict[int, datetime] = {}
        # A test clears it to let the time until the next attempt pass.
        self.postponed: dict[int, str] = {}
        self.unavailable = False
        self._clock = clock

    async def add(self, events: Sequence[CoreEvent]) -> None:
        if events:
            self._require_available()
        for event in events:
            if all(stored.event_id != event.event_id for stored in self.events):
                self.events.append(event)

    async def list_pending(self, limit: int) -> list[OutboxMessage]:
        self._require_available()
        waiting = self.published.keys() | self.postponed.keys()
        envelopes = {number: CoreEventMapper.to_contract(event) for number, event in enumerate(self.events, start=1)}
        return [
            OutboxMessage(id=number, event_type=envelope.event_type, body=envelope.model_dump(mode="json"))
            for number, envelope in envelopes.items()
            if number not in waiting
        ][:limit]

    async def mark_published(self, message_id: int) -> None:
        self._require_available()
        self.published[message_id] = self._clock()

    async def mark_failed(self, message_id: int, error: str) -> None:
        self._require_available()
        self.postponed[message_id] = error

    async def delete_published(self, before: datetime) -> int:
        self._require_available()
        return sum(published_at < before for published_at in self.published.values())

    def _require_available(self) -> None:
        if self.unavailable:
            raise DependencyUnavailableError()


class FakeCvRepository(ICandidateCvRepository):
    def __init__(self, cv: CandidateCv | None = None) -> None:
        self.cv = cv
        self.requested: list[UUID] = []

    async def get(self, correlation_id: UUID) -> CandidateCv | None:
        self.requested.append(correlation_id)
        return self.cv


class InMemoryAssessmentRepository(IAssessmentRepository):
    def __init__(self) -> None:
        self.assessments: dict[UUID, Assessment] = {}
        self.reviews: list[tuple[UUID, str, ReviewEntry]] = []

    async def get(self, session_id: UUID) -> Assessment | None:
        return self.assessments.get(session_id)

    async def save(self, assessment: Assessment) -> None:
        focus = tuple(replace(item, review=()) for item in assessment.focus)
        self.assessments.setdefault(assessment.session_id, replace(assessment, focus=focus))

    async def add_review(self, session_id: UUID, focus_id: str, entry: ReviewEntry) -> None:
        self.reviews.append((session_id, focus_id, entry))

    async def list_reviews(self, session_id: UUID) -> dict[str, list[ReviewEntry]]:
        grouped: dict[str, list[ReviewEntry]] = {}
        for stored_session, focus_id, entry in sorted(self.reviews, key=lambda review: review[2].created_at):
            if stored_session == session_id:
                grouped.setdefault(focus_id, []).append(entry)
        return grouped


class InMemoryCompletionOutboxRepository(ICompletionOutboxRepository):
    def __init__(self) -> None:
        self.events: dict[UUID, AssessmentCompleted] = {}
        self.published: set[UUID] = set()
        # A test clears it to let the time until the next attempt pass.
        self.postponed: dict[UUID, str] = {}
        self.unavailable = False

    def add(self, events: Sequence[AssessmentCompleted]) -> None:
        if events:
            self._require_available()
        for event in events:
            self.events.setdefault(event.event_id, event)

    async def list_pending(self, limit: int) -> list[AssessmentCompleted]:
        self._require_available()
        waiting = self.published | self.postponed.keys()
        return [event for event in self.events.values() if event.event_id not in waiting][:limit]

    async def mark_published(self, event_id: UUID) -> None:
        self._require_available()
        self.published.add(event_id)

    async def mark_failed(self, event_id: UUID, error: str) -> None:
        self._require_available()
        self.postponed[event_id] = error

    def _require_available(self) -> None:
        if self.unavailable:
            raise DependencyUnavailableError()


class InMemoryFeedbackRepository(IFeedbackRepository):
    def __init__(self) -> None:
        self.versions: list[FeedbackEntry] = []

    async def latest(self, session_id: UUID) -> FeedbackEntry | None:
        versions = [v for v in self.versions if v.session_id == session_id]
        return max(versions, key=lambda v: v.version) if versions else None

    async def append(self, feedback: FeedbackEntry) -> bool:
        if any(v.session_id == feedback.session_id and v.version == feedback.version for v in self.versions):
            return False
        self.versions.append(feedback)
        return True


class InMemorySessionDataRepository(ISessionDataRepository):
    def __init__(
        self,
        events: InMemoryInterviewEventRepository,
        assessments: InMemoryAssessmentRepository,
        feedback: InMemoryFeedbackRepository,
    ) -> None:
        self._events = events
        self._assessments = assessments
        self._feedback = feedback

    async def erase(self, session_id: UUID) -> dict[str, int]:
        reviews = [review for review in self._assessments.reviews if review[0] != session_id]
        versions = [version for version in self._feedback.versions if version.session_id != session_id]
        deleted = {
            "events": len(self._events.events.pop(session_id, [])),
            "assessments": int(self._assessments.assessments.pop(session_id, None) is not None),
            "reviews": len(self._assessments.reviews) - len(reviews),
            "feedback": len(self._feedback.versions) - len(versions),
        }
        self._events.erased.add(session_id)
        self._assessments.reviews = reviews
        self._feedback.versions = versions
        return deleted

    async def erase_cv(self, session_id: UUID) -> int:
        events = self._events.events.get(session_id, [])
        changed = 0
        for index, event in enumerate(events):
            if isinstance(event, SessionStarted) and event.context is not None and event.context.cv is not None:
                events[index] = replace(event, context=replace(event.context, cv=CandidateCv()))
                changed += 1
        return changed
