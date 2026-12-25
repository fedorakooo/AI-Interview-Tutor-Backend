"""The verdicts and the overall score. They come only from the evidence, without any model.

A change of a number here needs a new ``ALGORITHM_VERSION``. Hints, pauses and skipped questions have no rule of their
own: only the level of the evidence counts.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from platform_core.assessment.domain.session_result import Evidence, EvidenceLevel

ALGORITHM_VERSION: Final = "scoring-2"

LEVEL_POINTS: Final = {EvidenceLevel.STRONG: 2.0, EvidenceLevel.ADEQUATE: 1.0, EvidenceLevel.WEAK: 0.0}
SIGNAL_WEIGHT: Final = 0.25
STRONG_THRESHOLD: Final = 1.5
ADEQUATE_THRESHOLD: Final = 0.75


class Verdict(StrEnum):
    STRONG = "strong"
    ADEQUATE = "adequate"
    WEAK = "weak"
    NOT_ASSESSED = "not_assessed"


# From the worst to the best.
VERDICT_ORDER: Final = (Verdict.NOT_ASSESSED, Verdict.WEAK, Verdict.ADEQUATE, Verdict.STRONG)
VERDICT_POINTS: Final = {Verdict.STRONG: 100, Verdict.ADEQUATE: 50, Verdict.WEAK: 0}


@dataclass(frozen=True, kw_only=True)
class Topic:
    """A topic of the template. ``id`` stays the same in the later versions of the template."""

    id: str
    title: str
    required: bool
    weight: int
    min_evidence: int
    must_cover: tuple[str, ...] = ()
    strong_signals: tuple[str, ...] = ()
    weak_signals: tuple[str, ...] = ()


@dataclass(frozen=True)
class TopicScore:
    topic_id: str
    title: str
    required: bool
    weight: int
    verdict: Verdict


@dataclass(frozen=True)
class OverallScore:
    """``value`` is empty exactly when the report is partial."""

    value: int | None

    @property
    def is_partial(self) -> bool:
        return self.value is None


def compute_verdict(topic: Topic, evidence: Sequence[Evidence]) -> Verdict:
    """``evidence`` is only the one of this topic. What a side remark adds can only raise the verdict."""
    own = [item for item in evidence if not item.is_side]
    return max(_judge(topic, own), _judge(topic, evidence), key=VERDICT_ORDER.index)


def _judge(topic: Topic, evidence: Sequence[Evidence]) -> Verdict:
    count = len(evidence)
    if count == 0 or count < topic.min_evidence:
        return Verdict.NOT_ASSESSED
    signals = [signal for item in evidence for signal in item.matched_signals]
    strong_hits = sum(signal in topic.strong_signals for signal in signals)
    weak_hits = sum(signal in topic.weak_signals for signal in signals)
    base = sum(LEVEL_POINTS[item.level] for item in evidence) / count
    value = min(2.0, max(0.0, base + SIGNAL_WEIGHT * (strong_hits - weak_hits) / count))
    if value >= STRONG_THRESHOLD:
        # The signals alone never make a topic strong.
        has_strong_answer = any(item.level == EvidenceLevel.STRONG for item in evidence)
        return Verdict.STRONG if has_strong_answer and not weak_hits else Verdict.ADEQUATE
    return Verdict.ADEQUATE if value >= ADEQUATE_THRESHOLD else Verdict.WEAK


def compute_overall(scores: Iterable[TopicScore]) -> OverallScore:
    """The weighted average of the assessed topics, where a half is rounded up."""
    scores = list(scores)
    assessed = [item for item in scores if item.verdict != Verdict.NOT_ASSESSED]
    if not assessed or any(item.required and item.verdict == Verdict.NOT_ASSESSED for item in scores):
        return OverallScore(None)
    weight = sum(item.weight for item in assessed)
    points = sum(VERDICT_POINTS[item.verdict] * item.weight for item in assessed)
    return OverallScore((2 * points + weight) // (2 * weight))
