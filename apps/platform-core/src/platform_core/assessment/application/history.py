"""What a person reads about their own interviews. An organization never gets these details."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from uuid import UUID

from platform_core.assessment.application.interfaces import IAssessmentUnitOfWork, IInterviewResults
from platform_core.assessment.domain.assessment import Assessment, Feedback
from platform_core.assessment.domain.errors import (
    AssessmentNotFoundError,
    FeedbackNotFoundError,
    TranscriptNotReadyError,
)
from platform_core.assessment.domain.report import ReportDetails
from platform_core.assessment.domain.scoring import TopicScore
from platform_core.assessment.domain.session_result import Message
from platform_core.platform.pagination import Cursor
from platform_core.training.public import (
    SessionNotFoundError,
    SessionStatus,
    SessionSummary,
    find_own_sessions,
    get_own_session,
)
from platform_core.workspaces.public import Permission, require_access


@dataclass(frozen=True)
class HistoryEntry:
    """``assessment`` is empty until the interview ends, and for good when it ends without a result."""

    session: SessionSummary
    assessment: Assessment | None


@dataclass(frozen=True)
class HistoryPage:
    entries: Sequence[HistoryEntry]
    next_cursor: Cursor | None


@dataclass(frozen=True)
class Report:
    """The scores appear before the texts. ``details`` are deleted earlier than the scores."""

    assessment: Assessment
    scores: Sequence[TopicScore]
    details: ReportDetails | None = field(repr=False)


class ListInterviews:
    def __init__(self, unit_of_work: Callable[[], IAssessmentUnitOfWork]) -> None:
        self._unit_of_work = unit_of_work

    async def __call__(self, workspace_id: UUID, user_id: UUID, *, limit: int, after: Cursor | None) -> HistoryPage:
        async with self._unit_of_work() as uow:
            await require_access(workspace_id, user_id, Permission.VIEW, uow)
            found = await find_own_sessions(workspace_id, user_id, uow, limit=limit + 1, after=after)
            sessions = found[:limit]
            assessments = await uow.assessments.find_by_sessions([item.id for item in sessions])
        last = sessions[-1] if len(found) > limit else None
        return HistoryPage(
            entries=[HistoryEntry(item, assessments.get(item.id)) for item in sessions],
            next_cursor=Cursor(last.created_at, last.id) if last else None,
        )


class GetInterview:
    def __init__(self, unit_of_work: Callable[[], IAssessmentUnitOfWork]) -> None:
        self._unit_of_work = unit_of_work

    async def __call__(self, workspace_id: UUID, user_id: UUID, session_id: UUID) -> HistoryEntry:
        async with self._unit_of_work() as uow:
            session = await _get_session(workspace_id, user_id, session_id, uow)
            return HistoryEntry(session, await uow.assessments.get_by_session(session_id))


class GetReport:
    def __init__(self, unit_of_work: Callable[[], IAssessmentUnitOfWork]) -> None:
        self._unit_of_work = unit_of_work

    async def __call__(self, workspace_id: UUID, user_id: UUID, session_id: UUID) -> Report:
        async with self._unit_of_work() as uow:
            assessment = await _get_assessment(workspace_id, user_id, session_id, uow)
            return Report(
                assessment=assessment,
                scores=await uow.assessments.get_scores(assessment.id),
                details=await uow.assessments.get_details(assessment.id),
            )


class GetOwnFeedback:
    def __init__(self, unit_of_work: Callable[[], IAssessmentUnitOfWork]) -> None:
        self._unit_of_work = unit_of_work

    async def __call__(self, workspace_id: UUID, user_id: UUID, session_id: UUID) -> Feedback:
        async with self._unit_of_work() as uow:
            assessment = await _get_assessment(workspace_id, user_id, session_id, uow)
            feedback = await uow.feedback.get_by_assessment(assessment.id)
        if feedback is None:
            raise FeedbackNotFoundError()
        return feedback


class GetOwnTranscript:
    def __init__(self, unit_of_work: Callable[[], IAssessmentUnitOfWork], interviews: IInterviewResults) -> None:
        self._unit_of_work = unit_of_work
        self._interviews = interviews

    async def __call__(self, workspace_id: UUID, user_id: UUID, session_id: UUID) -> Sequence[Message]:
        async with self._unit_of_work() as uow:
            session = await _get_session(workspace_id, user_id, session_id, uow)
        # Runtime gives a transcript only for these two endings.
        if session.status not in (SessionStatus.COMPLETED, SessionStatus.ABANDONED):
            raise TranscriptNotReadyError()
        result = await self._interviews.get(session_id)
        return [message for _, message in sorted(result.messages.items())]


async def _get_session(
    workspace_id: UUID, user_id: UUID, session_id: UUID, uow: IAssessmentUnitOfWork
) -> SessionSummary:
    await require_access(workspace_id, user_id, Permission.VIEW, uow)
    session = await get_own_session(workspace_id, user_id, session_id, uow)
    if session is None:
        raise SessionNotFoundError()
    return session


async def _get_assessment(
    workspace_id: UUID, user_id: UUID, session_id: UUID, uow: IAssessmentUnitOfWork
) -> Assessment:
    await require_access(workspace_id, user_id, Permission.VIEW, uow)
    assessment = await uow.assessments.get_by_session(session_id)
    if assessment is None or (assessment.workspace_id, assessment.user_id) != (workspace_id, user_id):
        raise AssessmentNotFoundError()
    return assessment
