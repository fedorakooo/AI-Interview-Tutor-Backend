import pytest

from platform_core.assessment.domain.scoring import Topic, TopicScore, Verdict, compute_overall, compute_verdict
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


def evidence(level: EvidenceLevel, *signals: str) -> Evidence:
    return Evidence(
        topic_id=TOPIC.id,
        question_seq=1,
        answer_seq=2,
        level=level,
        matched_signals=signals,
        quotes=(Quote(2, 0, 3, "abc"),),
        reasoning="reason",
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
