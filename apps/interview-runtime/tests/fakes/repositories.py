from collections.abc import Sequence
from dataclasses import replace
from uuid import UUID

from src.domain.entities.assessment import Assessment
from src.domain.entities.feedback_entry import FeedbackEntry
from src.domain.entities.review_entry import ReviewEntry
from src.domain.events.assessment_completed import AssessmentCompleted
from src.domain.events.outbound_event import OutboundEvent
from src.domain.events.session_event import SessionEvent
from src.domain.exceptions.dependency_errors import DependencyUnavailableError
from src.domain.exceptions.session_errors import EventSeqConflictError, SessionErasedError, SessionReplacedError
from src.domain.interfaces.repositories.assessment_repository import IAssessmentRepository
from src.domain.interfaces.repositories.candidate_cv_repository import ICandidateCvRepository
from src.domain.interfaces.repositories.completion_outbox_repository import ICompletionOutboxRepository
from src.domain.interfaces.repositories.feedback_repository import IFeedbackRepository
from src.domain.interfaces.repositories.interview_event_repository import IInterviewEventRepository
from src.domain.interfaces.repositories.session_data_repository import ISessionDataRepository
from src.domain.value_objects.candidate_cv import CandidateCv


class InMemoryInterviewEventRepository(IInterviewEventRepository):
    def __init__(self, outbox: "InMemoryCompletionOutboxRepository") -> None:
        self.events: dict[UUID, list[SessionEvent]] = {}
        self.epochs: dict[UUID, int] = {}
        self.erased: set[UUID] = set()
        self.unavailable = False
        self._outbox = outbox

    async def claim_epoch(self, session_id: UUID) -> int:
        if self.unavailable:
            raise DependencyUnavailableError()
        if session_id in self.erased:
            raise SessionErasedError()
        self.epochs[session_id] = self.epochs.get(session_id, 0) + 1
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
        self._outbox.add(messages)
        if events:
            self.events[session_id] = stored

    async def list_events(self, session_id: UUID) -> list[SessionEvent]:
        if self.unavailable:
            raise DependencyUnavailableError()
        return sorted(self.events.get(session_id, []), key=lambda event: event.seq)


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

    def add(self, events: Sequence[OutboundEvent]) -> None:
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
