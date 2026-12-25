from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from platform_core.assessment.adapters.repository import AssessmentRepository
from platform_core.assessment.domain.scoring import Verdict
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork


@dataclass(frozen=True)
class ScoredTopic:
    """``is_assisted`` tells that at least one answer about the topic followed a hint."""

    topic_id: str
    title: str
    verdict: Verdict
    is_assisted: bool


@dataclass(frozen=True, kw_only=True)
class ScoredReport:
    """``interview_ended_at`` is the moment when Core learned about the end. A new calculation does not change it."""

    interview_ended_at: datetime
    algorithm_version: str
    topics: tuple[ScoredTopic, ...]


async def get_scored_report(session_id: UUID, uow: SqlAlchemyUnitOfWork) -> ScoredReport | None:
    """Check no access, so it is only for the work that follows a report.

    Return None without scores, and also after the texts are erased, because the hints are known only from them.
    """
    repository = AssessmentRepository(uow.session)
    assessment = await repository.get_by_session(session_id)
    if assessment is None or assessment.algorithm_version is None:
        return None
    assisted = (await repository.find_assisted_topics([assessment.id])).get(assessment.id)
    if assisted is None:
        return None
    return ScoredReport(
        interview_ended_at=assessment.created_at,
        algorithm_version=assessment.algorithm_version,
        topics=tuple(
            ScoredTopic(item.topic_id, item.title, item.verdict, item.topic_id in assisted)
            for item in await repository.get_scores(assessment.id)
        ),
    )
