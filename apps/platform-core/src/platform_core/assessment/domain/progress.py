"""How the verdicts about one topic change from interview to interview. This is no level of a skill."""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from uuid import UUID

from platform_core.assessment.domain.scoring import VERDICT_POINTS, TopicScore, Verdict


class Change(StrEnum):
    IMPROVED = "improved"
    DECLINED = "declined"
    UNCHANGED = "unchanged"


@dataclass(frozen=True, kw_only=True)
class ScoredInterview:
    """``template_id`` is empty for an interview from a pasted text. ``assisted_topics`` had an answer after a hint."""

    session_id: UUID
    template_id: UUID | None
    level: str
    finished_at: datetime
    is_partial: bool
    scores: Sequence[TopicScore]
    assisted_topics: frozenset[str]


@dataclass(frozen=True, kw_only=True)
class TopicResult:
    session_id: UUID
    finished_at: datetime
    level: str
    verdict: Verdict
    is_assisted: bool
    is_report_partial: bool


@dataclass(frozen=True, kw_only=True)
class TopicProgress:
    """``results`` go from the oldest to the latest. A result without a verdict is shown but never compared."""

    topic_id: str
    template_id: UUID | None
    title: str
    results: tuple[TopicResult, ...]

    @property
    def change(self) -> Change | None:
        """Compare the two latest verdicts. One verdict is neither a rise nor a fall."""
        if len(latest := self._latest_verdicts()) < 2:
            return None
        before, after = (VERDICT_POINTS[verdict] for verdict in latest)
        if before == after:
            return Change.UNCHANGED
        return Change.IMPROVED if after > before else Change.DECLINED

    @property
    def is_weak(self) -> bool:
        """The latest verdict is weak."""
        return self._latest_verdicts()[-1:] == [Verdict.WEAK]

    @property
    def is_recurring_weakness(self) -> bool:
        return self._latest_verdicts() == [Verdict.WEAK, Verdict.WEAK]

    def _latest_verdicts(self) -> list[Verdict]:
        verdicts: list[Verdict] = [item.verdict for item in self.results if item.verdict != Verdict.NOT_ASSESSED]
        return verdicts[-2:]


def build_progress(interviews: Iterable[ScoredInterview]) -> list[TopicProgress]:
    """Group the results by topic. The topics of the latest interview come first, with their latest titles.

    An id is stable only inside its template: two templates of an organization can both use ``sql``, and every name
    without Latin letters becomes ``focus``. Without a template the topic belongs to its interview alone.
    """
    latest_first = sorted(interviews, key=lambda item: (item.finished_at, item.session_id), reverse=True)
    found: dict[tuple[UUID, str], list[tuple[ScoredInterview, TopicScore]]] = {}
    for interview in latest_first:
        for score in interview.scores:
            key = (interview.template_id or interview.session_id, score.topic_id)
            found.setdefault(key, []).append((interview, score))
    return [
        TopicProgress(
            topic_id=topic_id,
            template_id=results[0][0].template_id,
            title=results[0][1].title,
            results=tuple(_to_result(interview, score) for interview, score in reversed(results)),
        )
        for (_, topic_id), results in found.items()
    ]


def _to_result(interview: ScoredInterview, score: TopicScore) -> TopicResult:
    return TopicResult(
        session_id=interview.session_id,
        finished_at=interview.finished_at,
        level=interview.level,
        verdict=score.verdict,
        is_assisted=score.topic_id in interview.assisted_topics,
        is_report_partial=interview.is_partial,
    )
