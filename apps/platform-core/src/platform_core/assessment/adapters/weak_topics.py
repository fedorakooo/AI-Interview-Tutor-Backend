from dataclasses import dataclass
from uuid import UUID

from platform_core.assessment.adapters.repository import AssessmentRepository
from platform_core.assessment.domain.assessment import AssessmentStatus
from platform_core.assessment.domain.scoring import Verdict
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork


@dataclass(frozen=True)
class WeakTopic:
    topic_id: str
    title: str


async def get_weak_topics(session_id: UUID, uow: SqlAlchemyUnitOfWork) -> list[WeakTopic] | None:
    """Return the weak topics in the order of the template, or None while there are no scores. Check no access."""
    assessments = AssessmentRepository(uow.session)
    assessment = await assessments.get_by_session(session_id)
    if assessment is None or assessment.status == AssessmentStatus.COLLECTING:
        return None
    scores = await assessments.get_scores(assessment.id)
    return [WeakTopic(item.topic_id, item.title) for item in scores if item.verdict == Verdict.WEAK]
