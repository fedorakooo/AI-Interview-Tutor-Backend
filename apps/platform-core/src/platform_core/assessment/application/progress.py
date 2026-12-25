from collections.abc import Callable
from uuid import UUID

from platform_core.assessment.application.interfaces import IAssessmentUnitOfWork
from platform_core.assessment.domain.progress import ScoredInterview, TopicProgress, build_progress
from platform_core.training.public import find_own_finished_sessions
from platform_core.workspaces.public import Permission, require_access


class GetTrainingProgress:
    """Only the own interviews of this workspace count, so personal and corporate results never meet."""

    def __init__(self, unit_of_work: Callable[[], IAssessmentUnitOfWork]) -> None:
        self._unit_of_work = unit_of_work

    async def __call__(self, workspace_id: UUID, user_id: UUID) -> list[TopicProgress]:
        async with self._unit_of_work() as uow:
            await require_access(workspace_id, user_id, Permission.VIEW, uow)
            return await read_progress(workspace_id, user_id, uow)


async def read_progress(workspace_id: UUID, user_id: UUID, uow: IAssessmentUnitOfWork) -> list[TopicProgress]:
    """The caller has checked the access to the workspace."""
    sessions = await find_own_finished_sessions(workspace_id, user_id, uow)
    assessments = await uow.assessments.find_by_sessions([item.id for item in sessions])
    assessment_ids = [item.id for item in assessments.values()]
    scores = await uow.assessments.find_scores(assessment_ids)
    assisted = await uow.assessments.find_assisted_topics(assessment_ids)
    return build_progress(
        ScoredInterview(
            session_id=session.id,
            template_id=session.template_id,
            level=session.level,
            finished_at=session.finished_at,
            is_partial=assessment.is_partial is True,
            scores=scores[assessment.id],
            assisted_topics=assisted.get(assessment.id, frozenset()),
        )
        for session in sessions
        if (assessment := assessments.get(session.id)) and assessment.id in scores
    )
