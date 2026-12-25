from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from platform_core.assessment.domain.progress import Change, ScoredInterview, TopicProgress, build_progress
from platform_core.assessment.domain.scoring import TopicScore, Verdict

STRONG, ADEQUATE, WEAK, NOT_ASSESSED = Verdict.STRONG, Verdict.ADEQUATE, Verdict.WEAK, Verdict.NOT_ASSESSED
TEMPLATE = uuid4()
START = datetime(2026, 12, 1, tzinfo=UTC)


def interview(
    day: int,
    verdicts: dict[str, Verdict],
    *,
    template_id: UUID | None = TEMPLATE,
    title: str = "Topic",
    level: str = "junior",
    is_partial: bool = False,
    assisted: tuple[str, ...] = (),
) -> ScoredInterview:
    return ScoredInterview(
        session_id=uuid4(),
        template_id=template_id,
        level=level,
        finished_at=START + timedelta(days=day),
        is_partial=is_partial,
        scores=[TopicScore(topic_id, title, True, 50, verdict) for topic_id, verdict in verdicts.items()],
        assisted_topics=frozenset(assisted),
    )


def progress(*verdicts: Verdict) -> TopicProgress:
    [topic] = build_progress([interview(day, {"sql": verdict}) for day, verdict in enumerate(verdicts)])
    return topic


@pytest.mark.parametrize(
    ("verdicts", "change"),
    [
        ([STRONG], None),
        ([NOT_ASSESSED], None),
        ([NOT_ASSESSED, WEAK], None),
        ([STRONG, NOT_ASSESSED], None),
        ([WEAK, ADEQUATE], Change.IMPROVED),
        ([STRONG, ADEQUATE], Change.DECLINED),
        ([ADEQUATE, ADEQUATE], Change.UNCHANGED),
        ([STRONG, WEAK, ADEQUATE], Change.IMPROVED),
        ([WEAK, NOT_ASSESSED, STRONG], Change.IMPROVED),
        ([WEAK, STRONG, NOT_ASSESSED], Change.IMPROVED),
    ],
)
def test_change_compares_the_two_latest_verdicts(verdicts: list[Verdict], change: Change | None) -> None:
    assert progress(*verdicts).change == change


@pytest.mark.parametrize(
    ("verdicts", "is_weak"),
    [([], False), ([WEAK], True), ([STRONG, WEAK], True), ([WEAK, NOT_ASSESSED], True), ([WEAK, ADEQUATE], False)],
)
def test_topic_is_weak_by_its_latest_verdict(verdicts: list[Verdict], is_weak: bool) -> None:
    assert progress(*(verdicts or [NOT_ASSESSED])).is_weak is is_weak


@pytest.mark.parametrize(
    ("verdicts", "is_recurring"),
    [
        ([WEAK], False),
        ([WEAK, NOT_ASSESSED], False),
        ([WEAK, WEAK], True),
        ([STRONG, WEAK, WEAK], True),
        ([WEAK, NOT_ASSESSED, WEAK, NOT_ASSESSED], True),
        ([WEAK, WEAK, ADEQUATE], False),
        ([WEAK, ADEQUATE, WEAK], False),
    ],
)
def test_weakness_recurs_when_the_two_latest_verdicts_are_weak(verdicts: list[Verdict], is_recurring: bool) -> None:
    assert progress(*verdicts).is_recurring_weakness is is_recurring


def test_results_go_from_the_oldest_with_the_marks_of_their_interviews() -> None:
    first = interview(1, {"sql": WEAK, "http": WEAK}, title="Old", is_partial=True, assisted=("sql",))
    second = interview(2, {"sql": STRONG}, title="New", level="senior")

    sql, http = build_progress([second, first])

    assert (sql.topic_id, sql.title, http.topic_id, http.title) == ("sql", "New", "http", "Old")
    assert [
        (item.session_id, item.finished_at, item.level, item.verdict, item.is_assisted, item.is_report_partial)
        for item in sql.results
    ] == [
        (first.session_id, first.finished_at, "junior", WEAK, True, True),
        (second.session_id, second.finished_at, "senior", STRONG, False, False),
    ]
    assert [item.is_assisted for item in http.results] == [False]


def test_same_id_in_two_templates_is_two_topics() -> None:
    other = uuid4()

    topics = build_progress([interview(1, {"focus": WEAK}), interview(2, {"focus": STRONG}, template_id=other)])

    assert [(item.template_id, item.change, len(item.results)) for item in topics] == [
        (other, None, 1),
        (TEMPLATE, None, 1),
    ]


def test_topic_without_a_template_never_matches() -> None:
    pasted = [interview(day, {"sql": WEAK}, template_id=None) for day in (1, 2)]

    topics = build_progress([*pasted, interview(3, {"sql": WEAK})])

    assert [(item.template_id, len(item.results)) for item in topics] == [(TEMPLATE, 1), (None, 1), (None, 1)]
    assert not any(item.is_recurring_weakness for item in topics)


def test_no_interviews_give_no_topics() -> None:
    assert build_progress([]) == []
