"""The verdict rules of the former report in Interview Runtime, kept only to compare them with the current ones.

They are FocusVerdictCalculator from commit b0032f5^ without the confidence, which the new report does not have.
"""

from collections.abc import Sequence
from typing import Final

from platform_core.assessment.domain.scoring import Topic, Verdict
from platform_core.assessment.domain.session_result import Evidence, EvidenceLevel

LEVEL_POINTS: Final = {EvidenceLevel.STRONG: 2.0, EvidenceLevel.ADEQUATE: 1.0, EvidenceLevel.WEAK: 0.0}
SIGNAL_WEIGHT: Final = 0.25
STRONG_THRESHOLD: Final = 1.5
ADEQUATE_THRESHOLD: Final = 0.75


def compute_old_verdict(topic: Topic, evidence: Sequence[Evidence]) -> Verdict:
    count = len(evidence)
    if count < topic.min_evidence:
        return Verdict.NOT_ASSESSED

    strong_hits = sum(1 for item in evidence for signal in item.matched_signals if signal in topic.strong_signals)
    weak_hits = sum(1 for item in evidence for signal in item.matched_signals if signal in topic.weak_signals)
    base = sum(LEVEL_POINTS[item.level] for item in evidence) / count
    value = min(2.0, max(0.0, base + SIGNAL_WEIGHT * (strong_hits - weak_hits) / count))

    if value >= STRONG_THRESHOLD:
        verdict = Verdict.STRONG
    elif value >= ADEQUATE_THRESHOLD:
        verdict = Verdict.ADEQUATE
    else:
        verdict = Verdict.WEAK
    if weak_hits and verdict == Verdict.STRONG:
        verdict = Verdict.ADEQUATE
    return verdict
