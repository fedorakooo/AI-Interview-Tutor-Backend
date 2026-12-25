from collections.abc import Sequence
from dataclasses import dataclass, field
from uuid import UUID

from platform_core.assessment.adapters.repository import AssessmentRepository
from platform_core.assessment.domain.report import without_quotes
from platform_core.assessment.domain.scoring import Verdict
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork


@dataclass(frozen=True, kw_only=True)
class TopicNarrative:
    """``covered`` and ``missed`` are points of the template. The texts are empty when the report has none."""

    topic_id: str
    title: str
    verdict: Verdict
    covered: tuple[str, ...]
    missed: tuple[str, ...]
    explanation: str | None = field(repr=False)
    improvement: str | None = field(repr=False)


@dataclass(frozen=True, kw_only=True)
class ReportNarrative:
    is_partial: bool
    summary: str | None = field(repr=False)
    topics: tuple[TopicNarrative, ...] = field(repr=False)


async def find_report_narratives(session_ids: Sequence[UUID], uow: SqlAlchemyUnitOfWork) -> dict[UUID, ReportNarrative]:
    """Return the texts of the finished reports by the id of the session.

    There are no quotes, no reasoning about an answer, no transcript and no CV. A text of the report that repeats the
    person is left out. A report without its texts, for example an erased one, is missing.

    No owner and no workspace is checked: the caller must have checked the access to every one of these sessions.
    """
    repository = AssessmentRepository(uow.session)
    found = await repository.find_by_sessions(session_ids)
    finished = {session_id: item for session_id, item in found.items() if item.is_finished_report}
    assessment_ids = [item.id for item in finished.values()]
    scores = await repository.find_scores(assessment_ids)
    details = await repository.find_details(assessment_ids)
    narratives = {}
    for session_id, item in finished.items():
        report = details.get(item.id)
        if report is None:
            continue
        topics, quotes = {topic.topic_id: topic for topic in report.topics}, report.quotes
        narratives[session_id] = ReportNarrative(
            is_partial=item.is_partial is not False,
            summary=without_quotes(report.summary, quotes),
            topics=tuple(
                TopicNarrative(
                    topic_id=score.topic_id,
                    title=score.title,
                    verdict=score.verdict,
                    covered=topic.covered,
                    missed=topic.missed,
                    explanation=without_quotes(topic.explanation, quotes),
                    improvement=without_quotes(topic.improvement, quotes),
                )
                for score in scores.get(item.id, ())
                if (topic := topics.get(score.topic_id))
            ),
        )
    return narratives
