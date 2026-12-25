from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

from platform_core.assessment.adapters.repository import AssessmentRepository
from platform_core.assessment.domain.assessment import AssessmentStatus
from platform_core.assessment.domain.scoring import Verdict
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork


@dataclass(frozen=True)
class TopicVerdict:
    topic_id: str
    title: str
    verdict: Verdict


@dataclass(frozen=True, kw_only=True)
class SessionScores:
    """The part of a report that an organization may see. ``topics`` are empty before the scores and without them."""

    status: AssessmentStatus
    overall_score: int | None
    is_partial: bool | None
    topics: tuple[TopicVerdict, ...]


async def find_session_scores(session_ids: Sequence[UUID], uow: SqlAlchemyUnitOfWork) -> dict[UUID, SessionScores]:
    """Return the scores by the id of the session. A session without a report is left out.

    No owner and no workspace is checked: the caller must have checked the access to every one of these sessions.
    """
    repository = AssessmentRepository(uow.session)
    assessments = await repository.find_by_sessions(session_ids)
    scores = await repository.find_scores([item.id for item in assessments.values()])
    return {
        session_id: SessionScores(
            status=item.status,
            overall_score=item.overall_score,
            is_partial=item.is_partial,
            topics=tuple(TopicVerdict(score.topic_id, score.title, score.verdict) for score in scores.get(item.id, ())),
        )
        for session_id, item in assessments.items()
    }
