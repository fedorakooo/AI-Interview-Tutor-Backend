from dataclasses import replace
from uuid import UUID

from src.domain.entities.assessment import Assessment
from src.domain.entities.feedback_entry import FeedbackEntry
from src.domain.entities.review_entry import ReviewEntry
from src.domain.events.assessment_completed import AssessmentCompleted
from src.domain.events.session_event import SessionEvent
from src.domain.exceptions.dependency_errors import DependencyUnavailableError
from src.domain.exceptions.session_errors import EventSeqConflictError
from src.domain.interfaces.repositories.assessment_repository import IAssessmentRepository
from src.domain.interfaces.repositories.candidate_cv_repository import ICandidateCvRepository
from src.domain.interfaces.repositories.completion_outbox_repository import ICompletionOutboxRepository
from src.domain.interfaces.repositories.feedback_repository import IFeedbackRepository
from src.domain.interfaces.repositories.interview_event_repository import IInterviewEventRepository
from src.domain.interfaces.repositories.session_data_repository import ISessionDataRepository
from src.domain.value_objects.candidate_cv import CandidateCv


class InMemoryInterviewEventRepository(IInterviewEventRepository):
    def __init__(self) -> None:
        self.events: dict[UUID, list[SessionEvent]] = {}
        self.unavailable = False

    async def append(self, event: SessionEvent) -> None:
        if self.unavailable:
            raise DependencyUnavailableError()
        stored = self.events.get(event.session_id, [])
        if any(existing.seq == event.seq for existing in stored):
            raise EventSeqConflictError()
        # As in the databases, an event id is unique over all sessions and has the same error.
        if any(existing.event_id == event.event_id for events in self.events.values() for existing in events):
            raise EventSeqConflictError()
        self.events.setdefault(event.session_id, []).append(event)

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
        self.unavailable = False

    async def enqueue(self, event: AssessmentCompleted) -> None:
        self._require_available()
        self.events.setdefault(event.event_id, event)

    async def list_pending(self, limit: int) -> list[AssessmentCompleted]:
        self._require_available()
        return [e for e in self.events.values() if e.event_id not in self.published][:limit]

    async def mark_published(self, event_id: UUID) -> None:
        self._require_available()
        self.published.add(event_id)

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
        self._assessments.reviews = reviews
        self._feedback.versions = versions
        return deleted
