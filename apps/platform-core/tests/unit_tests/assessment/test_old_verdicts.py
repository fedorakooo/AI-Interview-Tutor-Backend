"""The current verdicts differ from the former ones only by the two changes of scoring-2."""

from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import replace
from itertools import combinations_with_replacement, product
from typing import Any

import pytest

from platform_core.assessment.domain.scoring import VERDICT_ORDER, Topic, Verdict, compute_verdict
from platform_core.assessment.domain.session_result import Evidence, EvidenceLevel, Quote
from tests.unit_tests.assessment.old_verdicts import compute_old_verdict
from tests.unit_tests.assessment.samples import SAMPLES, TOPICS, sample_result

TOPIC = Topic(
    id="databases",
    title="Databases",
    required=True,
    weight=100,
    min_evidence=1,
    strong_signals=("Reads the plan", "Knows isolation"),
    weak_signals=("Trusts the ORM", "Skips the plan"),
)
SIGNALS = (
    (),
    ("Reads the plan",),
    ("Reads the plan", "Knows isolation"),
    ("Trusts the ORM",),
    ("Trusts the ORM", "Skips the plan"),
    ("Reads the plan", "Trusts the ORM"),
    ("A signal of another topic",),
)


def item(level: EvidenceLevel, signals: tuple[str, ...], is_side: bool) -> Evidence:
    return Evidence(
        topic_id=TOPIC.id,
        question_seq=1,
        answer_seq=2,
        level=level,
        matched_signals=signals,
        quotes=(Quote(2, 0, 3, "abc"),),
        reasoning="reason",
        is_side=is_side,
    )


OWN = [item(level, signals, False) for level, signals in product(EvidenceLevel, SIGNALS)]
# A side remark never has weak signals and is never weak, but the rules must not depend on it.
SIDE = [replace(answer, is_side=True) for answer in OWN]


def variants(items: Sequence[Evidence], longest: int) -> Iterator[tuple[Evidence, ...]]:
    for count in range(longest + 1):
        yield from combinations_with_replacement(items, count)


def has_strong_answer(evidence: Sequence[Evidence]) -> bool:
    return any(answer.level == EvidenceLevel.STRONG for answer in evidence)


def limit_strong(topic: Topic, evidence: Sequence[Evidence]) -> Verdict:
    """The old verdict with only the second change: without a strong answer no signals make a topic strong."""
    old = compute_old_verdict(topic, evidence)
    return Verdict.ADEQUATE if old == Verdict.STRONG and not has_strong_answer(evidence) else old


@pytest.mark.parametrize("min_evidence", [1, 2, 3])
def test_without_side_remarks_only_a_strong_verdict_without_a_strong_answer_differs(min_evidence: int) -> None:
    topic = replace(TOPIC, min_evidence=min_evidence)
    changes: Counter[tuple[Verdict, Verdict]] = Counter()

    for evidence in variants(OWN, 4):
        old, new = compute_old_verdict(topic, evidence), compute_verdict(topic, evidence)
        if old != new:
            assert not has_strong_answer(evidence), evidence
            changes[old, new] += 1

    assert changes.keys() == {(Verdict.STRONG, Verdict.ADEQUATE)}


@pytest.mark.parametrize("min_evidence", [1, 2])
def test_side_remark_makes_no_difference_except_that_it_does_not_lower_a_topic(min_evidence: int) -> None:
    topic = replace(TOPIC, min_evidence=min_evidence)
    raised = 0

    for evidence in variants(OWN + SIDE, 3):
        old, new = limit_strong(topic, evidence), compute_verdict(topic, evidence)
        if old != new:
            own = [answer for answer in evidence if not answer.is_side]
            assert len(own) < len(evidence), evidence
            assert VERDICT_ORDER.index(new) > VERDICT_ORDER.index(old), evidence
            assert new == limit_strong(topic, own), evidence
            raised += 1

    assert raised


@pytest.mark.parametrize("case", SAMPLES["cases"], ids=lambda case: f"case-{SAMPLES['cases'].index(case)}")
def test_kept_rules_give_the_verdicts_of_the_old_journals(case: dict[str, Any]) -> None:
    result = sample_result(case["evidence"])

    found = {
        topic.id: compute_old_verdict(topic, [answer for answer in result.evidence if answer.topic_id == topic.id])
        for topic in TOPICS
    }

    assert found == {topic_id: expected["verdict"] for topic_id, expected in case["topics"].items()}
