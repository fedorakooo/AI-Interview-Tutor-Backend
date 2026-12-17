"""Complaints about a report. Only the platform team reads them, and an organization never does."""

from collections.abc import Callable, Sequence
from uuid import UUID

from platform_core.assessment.application.interfaces import FeedbackEntry, IAssessmentUnitOfWork, IInterviewResults
from platform_core.assessment.domain.assessment import Feedback
from platform_core.assessment.domain.errors import (
    AssessmentNotFoundError,
    FeedbackNotFoundError,
    ReportNotReadyError,
    TranscriptAccessDeniedError,
)
from platform_core.assessment.domain.session_result import Message
from platform_core.platform.clock import Clock
from platform_core.workspaces.public import Permission, require_access


class LeaveFeedback:
    def __init__(self, unit_of_work: Callable[[], IAssessmentUnitOfWork], clock: Clock) -> None:
        self._unit_of_work = unit_of_work
        self._clock = clock

    async def __call__(
        self, workspace_id: UUID, session_id: UUID, user_id: UUID, *, comment: str, transcript_access_granted: bool
    ) -> Feedback:
        """A repeat replaces the comment and the permission, so the person can also take the permission back."""
        async with self._unit_of_work() as uow:
            await require_access(workspace_id, user_id, Permission.TAKE_INTERVIEWS, uow)
            assessment = await uow.assessments.get_by_session(session_id)
            if assessment is None or (assessment.workspace_id, assessment.user_id) != (workspace_id, user_id):
                raise AssessmentNotFoundError()
            if not assessment.is_finished_report:
                raise ReportNotReadyError()
            feedback = Feedback(
                assessment_id=assessment.id,
                user_id=user_id,
                comment=comment,
                transcript_access_granted=transcript_access_granted,
                created_at=self._clock(),
            )
            feedback.id = await uow.feedback.save(feedback)
            return feedback


class ListFeedback:
    def __init__(self, unit_of_work: Callable[[], IAssessmentUnitOfWork]) -> None:
        self._unit_of_work = unit_of_work

    async def __call__(self, *, page: int, limit: int) -> tuple[list[FeedbackEntry], int]:
        async with self._unit_of_work() as uow:
            return await uow.feedback.find(limit=limit, offset=(page - 1) * limit)


class OpenTranscript:
    """The permission is checked again after the request to Runtime, because the author can take it back meanwhile.

    The audit record is stored before anybody sees the transcript.
    """

    def __init__(self, unit_of_work: Callable[[], IAssessmentUnitOfWork], interviews: IInterviewResults) -> None:
        self._unit_of_work = unit_of_work
        self._interviews = interviews

    async def __call__(self, feedback_id: UUID, *, actor_user_id: UUID) -> Sequence[Message]:
        async with self._unit_of_work() as uow:
            entry = await self._get_permitted(feedback_id, uow)
        result = await self._interviews.get(entry.assessment.session_id)
        async with self._unit_of_work() as uow:
            entry = await self._get_permitted(feedback_id, uow)
            uow.audit.record(
                "assessment.transcript_opened",
                actor_user_id=actor_user_id,
                target_type="interview_session",
                target_id=entry.assessment.session_id,
                workspace_id=entry.assessment.workspace_id,
                details={"feedback_id": str(feedback_id)},
            )
        return [message for _, message in sorted(result.messages.items())]

    @staticmethod
    async def _get_permitted(feedback_id: UUID, uow: IAssessmentUnitOfWork) -> FeedbackEntry:
        entry = await uow.feedback.get(feedback_id)
        if entry is None:
            raise FeedbackNotFoundError()
        if not entry.feedback.transcript_access_granted:
            raise TranscriptAccessDeniedError()
        return entry
