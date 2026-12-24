from dataclasses import replace
from itertools import combinations_with_replacement

import pytest

from platform_core.assessment.domain.scoring import (
    VERDICT_ORDER,
    Topic,
    TopicScore,
    Verdict,
    compute_overall,
    compute_verdict,
)
from platform_core.assessment.domain.session_result import Evidence, EvidenceLevel, Quote

STRONG, ADEQUATE, WEAK = EvidenceLevel.STRONG, EvidenceLevel.ADEQUATE, EvidenceLevel.WEAK
TOPIC = Topic(
    id="databases",
    title="Databases",
    required=True,
    weight=100,
    min_evidence=2,
    strong_signals=("Reads the plan", "Knows isolation"),
    weak_signals=("Trusts the ORM",),
)


def evidence(level: EvidenceLevel, *signals: str, is_side: bool = False) -> Evidence:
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


def score(verdict: Verdict, weight: int, *, required: bool = True) -> TopicScore:
    return TopicScore(f"topic_{weight}_{verdict}", "Topic", required, weight, verdict)


@pytest.mark.parametrize(
    ("levels", "verdict"),
    [
        ([], Verdict.NOT_ASSESSED),
        ([STRONG], Verdict.NOT_ASSESSED),
        ([STRONG, STRONG], Verdict.STRONG),
        ([STRONG, ADEQUATE], Verdict.STRONG),
        ([ADEQUATE, ADEQUATE], Verdict.ADEQUATE),
        ([STRONG, WEAK], Verdict.ADEQUATE),
        ([ADEQUATE, WEAK], Verdict.WEAK),
        ([WEAK, WEAK], Verdict.WEAK),
    ],
)
def test_verdict_follows_the_evidence_levels(levels: list[EvidenceLevel], verdict: Verdict) -> None:
    assert compute_verdict(TOPIC, [evidence(level) for level in levels]) == verdict


def test_matched_weak_signal_caps_a_strong_verdict() -> None:
    items = [evidence(STRONG), evidence(STRONG, "Trusts the ORM")]

    assert compute_verdict(TOPIC, items) == Verdict.ADEQUATE


def test_matched_strong_signals_lift_the_verdict() -> None:
    signalled = [evidence(WEAK, "Reads the plan"), evidence(ADEQUATE, "Knows isolation")]

    assert compute_verdict(TOPIC, [evidence(WEAK), evidence(ADEQUATE)]) == Verdict.WEAK
    assert compute_verdict(TOPIC, signalled) == Verdict.ADEQUATE


def test_example_of_the_specification_gives_79_percent() -> None:
    overall = compute_overall(
        [score(Verdict.STRONG, 40), score(Verdict.ADEQUATE, 30), score(Verdict.NOT_ASSESSED, 30, required=False)]
    )

    assert (overall.value, overall.is_partial) == (79, False)


@pytest.mark.parametrize(
    ("scores", "value"),
    [
        ([score(Verdict.WEAK, 100)], 0),
        ([score(Verdict.STRONG, 100)], 100),
        # 12.5 and 37.5: a half goes up, and not to the nearest even number.
        ([score(Verdict.STRONG, 1), score(Verdict.WEAK, 7)], 13),
        ([score(Verdict.ADEQUATE, 3), score(Verdict.WEAK, 1)], 38),
    ],
)
def test_overall_score_is_a_whole_number(scores: list[TopicScore], value: int) -> None:
    assert compute_overall(scores).value == value


@pytest.mark.parametrize(
    "scores",
    [
        [],
        [score(Verdict.NOT_ASSESSED, 100, required=False)],
        [score(Verdict.STRONG, 90), score(Verdict.NOT_ASSESSED, 10)],
    ],
)
def test_without_a_required_topic_there_is_no_overall_score(scores: list[TopicScore]) -> None:
    overall = compute_overall(scores)

    assert (overall.value, overall.is_partial) == (None, True)


def test_signals_alone_do_not_make_a_topic_strong() -> None:
    topic = replace(TOPIC, min_evidence=1)
    signals = ("Reads the plan", "Knows isolation")

    assert compute_verdict(topic, [evidence(ADEQUATE, *signals)]) == Verdict.ADEQUATE
    assert compute_verdict(topic, [evidence(ADEQUATE, *signals), evidence(ADEQUATE, *signals)]) == Verdict.ADEQUATE
    # With a strong answer the signals still lift the average of the others.
    assert compute_verdict(topic, [evidence(STRONG, *signals), evidence(WEAK, *signals)]) == Verdict.STRONG


LEVELS = (STRONG, ADEQUATE, WEAK)
OWN = [items for count in (1, 2, 3) for items in combinations_with_replacement(LEVELS, count)]


@pytest.mark.parametrize("min_evidence", [1, 2])
@pytest.mark.parametrize("own", OWN)
def test_remark_in_another_answer_never_lowers_a_verdict(own: tuple[EvidenceLevel, ...], min_evidence: int) -> None:
    topic = replace(TOPIC, min_evidence=min_evidence)
    answers = [evidence(level) for level in own]
    before = compute_verdict(topic, answers)

    for level in LEVELS:
        for count in (1, 2, 3):
            remarks = [evidence(level, "Trusts the ORM", is_side=True)] * count
            assert VERDICT_ORDER.index(compute_verdict(topic, answers + remarks)) >= VERDICT_ORDER.index(before)


def test_good_remark_can_raise_a_verdict() -> None:
    remark = evidence(STRONG, is_side=True)

    assert compute_verdict(TOPIC, [evidence(ADEQUATE), remark]) == Verdict.STRONG
    assert compute_verdict(TOPIC, [remark, remark]) == Verdict.STRONG
