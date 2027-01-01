from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from contracts.interview import InterviewLanguage, InterviewLevel

from platform_core.learning.entities import (
    CHECK_INTERVAL,
    CHECK_RETRY,
    FAILURES_TO_HIDE,
    LinkResult,
    MatchRequest,
    Source,
    SourceFormat,
    SourceLink,
    get_suitable_levels,
    order_sources,
)

NOW = datetime(2026, 12, 23, 12, tzinfo=UTC)


def source(title: str, format: SourceFormat, level: InterviewLevel = InterviewLevel.JUNIOR) -> Source:
    return Source(
        id=uuid4(),
        url=f"https://docs.example.org/{title}",
        title=title,
        format=format,
        level=level,
        language=InterviewLanguage.EN,
    )


def link() -> SourceLink:
    return SourceLink(source_id=uuid4(), url="https://docs.example.org/page", next_check_at=NOW)


@pytest.mark.parametrize("preferred", [None, *SourceFormat])
def test_preferred_format_changes_only_the_order(preferred: SourceFormat | None) -> None:
    sources = [source(f"{format}-{number}", format) for number in range(2) for format in SourceFormat]
    ordered = order_sources(sources, preferred)
    assert sorted(ordered, key=lambda item: item.url) == sorted(sources, key=lambda item: item.url)
    if preferred is not None:
        assert [item.format == preferred for item in ordered] == [True, True, False, False, False, False]


def test_closest_level_comes_first() -> None:
    easy = source("a", SourceFormat.BOOK, InterviewLevel.JUNIOR)
    close = source("b", SourceFormat.BOOK, InterviewLevel.MIDDLE)
    assert order_sources([easy, close], None) == [close, easy]


def test_harder_sources_do_not_suit() -> None:
    assert [len(get_suitable_levels(level)) for level in ("junior", "middle", "senior")] == [1, 2, 3]
    assert get_suitable_levels(InterviewLevel.MIDDLE) == (InterviewLevel.JUNIOR, InterviewLevel.MIDDLE)


def test_one_failure_hides_nothing_and_a_success_starts_again() -> None:
    checked = link()
    for _ in range(FAILURES_TO_HIDE - 1):
        checked.record(LinkResult.UNAVAILABLE, NOW, others_work=True)
    assert (checked.hidden_at, checked.next_check_at) == (None, NOW + CHECK_RETRY)
    checked.record(LinkResult.AVAILABLE, NOW, others_work=True)
    assert (checked.failures, checked.failing_since, checked.next_check_at) == (0, None, NOW + CHECK_INTERVAL)
    checked.record(LinkResult.UNAVAILABLE, NOW, others_work=True)
    assert checked.hidden_at is None


def test_repeated_failures_hide_the_link() -> None:
    checked = link()
    for _ in range(FAILURES_TO_HIDE):
        checked.record(LinkResult.UNAVAILABLE, NOW, others_work=False)
    assert checked.hidden_at == NOW


def test_own_loss_of_the_network_hides_nothing() -> None:
    checked = link()
    for _ in range(FAILURES_TO_HIDE + 5):
        checked.record(LinkResult.NO_ANSWER, NOW, others_work=False)
    assert checked.hidden_at is None
    checked.record(LinkResult.NO_ANSWER, NOW, others_work=True)
    assert checked.hidden_at == NOW


def test_refusal_of_robots_is_not_a_failure() -> None:
    checked = link()
    for _ in range(FAILURES_TO_HIDE + 5):
        checked.record(LinkResult.UNKNOWN, NOW, others_work=True)
    assert (checked.failures, checked.hidden_at, checked.checked_at) == (0, None, NOW)


def test_long_failure_of_the_model_costs_few_attempts() -> None:
    request = MatchRequest(session_id=uuid4(), created_at=NOW, due_at=NOW)
    moment, attempts = NOW, 0
    while not request.is_expired(moment):
        request.plan_retry(moment)
        assert request.due_at - moment >= timedelta(seconds=10)
        moment, attempts = request.due_at, attempts + 1
    assert attempts < 25
