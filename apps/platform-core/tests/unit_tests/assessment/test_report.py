import json
from dataclasses import replace
from typing import Any

import pytest

from platform_core.assessment.domain.errors import InconsistentResultError
from platform_core.assessment.domain.leaks import has_reference_answer
from platform_core.assessment.domain.report import ReportDetails, ReportTexts, TopicText, assess
from platform_core.assessment.domain.scoring import TopicScore, compute_overall
from platform_core.assessment.domain.session_result import SessionResult
from tests.unit_tests.assessment.samples import REFERENCE_ANSWERS, SAMPLES, TOPICS, sample_result


def build(result: SessionResult, language: str = "en") -> tuple[tuple[TopicScore, ...], ReportDetails]:
    return assess(TOPICS, result, language, REFERENCE_ANSWERS)


def texts(details: ReportDetails, summary: str = "Good work.", explanation: str = "Clear answers.") -> ReportTexts:
    return ReportTexts(
        summary=summary,
        topics={item.topic_id: TopicText(explanation, "Read more.") for item in details.topics_with_evidence},
        prompt_version="report-texts-1",
        model="openai:test",
    )


@pytest.mark.parametrize("case", SAMPLES["cases"], ids=lambda case: f"case-{SAMPLES['cases'].index(case)}")
def test_verdicts_are_the_same_as_in_the_old_reports(case: dict[str, Any]) -> None:
    scores, details = build(sample_result(case["evidence"]))

    expected = case["topics"]
    assert {item.topic_id: item.verdict.value for item in scores} == {
        topic_id: topic["verdict"] for topic_id, topic in expected.items()
    }
    for topic in details.topics:
        assert set(topic.covered) == set(expected[topic.topic_id]["covered"])
        assert set(topic.missed) == set(expected[topic.topic_id]["missed"])


def test_every_quote_is_an_exact_part_of_an_answer() -> None:
    result = sample_result()

    _, details = build(result)

    quotes = [(item.answer_seq, quote) for topic in details.topics for item in topic.evidence for quote in item.quotes]
    assert len(quotes) == 15
    for answer_seq, quote in quotes:
        assert result.messages[answer_seq].role == "candidate"
        assert quote in result.messages[answer_seq].text


@pytest.mark.parametrize("shift", [{"start": 1, "end": 1}, {"event_seq": -1}, {"event_seq": 1000}])
def test_wrong_quote_stops_the_report(shift: dict[str, int]) -> None:
    evidence = SAMPLES["result"]["evidence"]
    quote = {name: value + shift.get(name, 0) if name != "text" else value for name, value in _first_quote().items()}

    with pytest.raises(InconsistentResultError) as error:
        build(sample_result([{"quotes": [quote]}] + [{}] * (len(evidence) - 1)))

    assert quote["text"] not in str(error.value)


def _first_quote() -> dict[str, Any]:
    quote: dict[str, Any] = SAMPLES["result"]["evidence"][0]["quotes"][0]
    return quote


def test_evidence_of_an_unknown_topic_stops_the_report() -> None:
    with pytest.raises(InconsistentResultError):
        assess(TOPICS[1:], sample_result(), "en", [])


def test_answer_after_a_hint_is_marked_and_costs_nothing() -> None:
    count = len(SAMPLES["result"]["evidence"])
    plain_scores, _ = build(sample_result())
    hinted_scores, details = build(sample_result([{"is_assisted": True}] + [{}] * (count - 1)))

    marks = [item.is_assisted for topic in details.topics for item in topic.evidence]
    assert marks == [True] + [False] * (count - 1)
    assert hinted_scores == plain_scores
    assert compute_overall(hinted_scores) == compute_overall(plain_scores)


def test_skipped_answer_has_a_mark_and_no_quotes() -> None:
    """Its text is a standard phrase, so the report must not show it as the words of the person."""
    result = sample_result()
    answer_seq = result.evidence[0].answer_seq
    messages = {**result.messages, answer_seq: replace(result.messages[answer_seq], is_skipped=True)}

    _, details = build(replace(result, messages=messages))

    [first, second] = details.topics[0].evidence
    assert (first.is_skipped, first.quotes) == (True, ())
    assert not second.is_skipped and second.quotes


def test_reasoning_with_a_reference_answer_is_dropped() -> None:
    result = sample_result()
    leaking = replace(result.evidence[0], reasoning=f"Expected: {REFERENCE_ANSWERS[1]}")

    _, details = build(replace(result, evidence=(leaking, *result.evidence[1:])))

    assert details.topics[0].evidence[0].reasoning == ""
    assert details.topics[0].evidence[1].reasoning


@pytest.mark.parametrize(
    ("language", "strengths", "growth"),
    [
        ("en", "What went well: Python fundamentals", "What is worth preparing further: "),
        ("ru", "Что получилось хорошо: Python fundamentals", "Что стоит подтянуть: "),
        ("de", "What went well: Python fundamentals", "What is worth preparing further: "),
    ],
)
def test_summary_without_a_model_follows_the_verdicts(language: str, strengths: str, growth: str) -> None:
    _, details = build(sample_result(), language)

    lines = details.summary.splitlines()
    assert lines[0].startswith(strengths)
    assert lines[1].startswith(growth) and "blocking calls, task cancellation" in lines[1]
    # One answer is not enough for a verdict about the tests.
    assert "Testing" not in details.summary
    assert details.model is None


def test_good_texts_replace_the_summary_and_keep_the_evidence() -> None:
    _, details = build(sample_result())
    quote = details.topics[0].evidence[0].quotes[0]
    written = texts(details, explanation=f'You said "{quote}." and that is right. A "context manager" helps.')

    assert details.find_problem(written, REFERENCE_ANSWERS) is None
    ready = details.with_texts(written)

    assert (ready.summary, ready.prompt_version, ready.model) == ("Good work.", "report-texts-1", "openai:test")
    assert [item.evidence for item in ready.topics] == [item.evidence for item in details.topics]
    assert {item.improvement for item in ready.topics} == {"Read more."}


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        (f"The right answer: {REFERENCE_ANSWERS[1]}", "leak"),
        ("This topic is not_assessed.", "leak"),
        ("There is a red flag.", "leak"),
        ('You said "indexes are always a bad idea" here.', "invented_quote"),
        ("Вы сказали «индексы всегда только мешают базе» в ответе.", "invented_quote"),
    ],
)
def test_unsafe_texts_are_refused_in_every_field(text: str, problem: str) -> None:
    _, details = build(sample_result())
    plain = texts(details)
    # The last topic, so a check of only the first one is not enough.
    *_, topic_id = plain.topics
    improvement = {**plain.topics, topic_id: TopicText("Clear answers.", text)}

    assert details.find_problem(texts(details, summary=text), REFERENCE_ANSWERS) == problem
    assert details.find_problem(texts(details, explanation=text), REFERENCE_ANSWERS) == problem
    assert details.find_problem(replace(plain, topics=improvement), REFERENCE_ANSWERS) == problem


@pytest.mark.parametrize(
    "link",
    ["Read https://foreign.test/indexes first.", "Start at go.dev/tour/.", "Read docs.rs/tokio."],
)
def test_only_the_text_with_a_link_is_left_out(link: str) -> None:
    _, details = build(sample_result())
    first, *_, last = texts(details).topics

    without_summary = details.with_texts(texts(details, summary=link))
    assert without_summary.summary == details.summary
    assert all(item.explanation for item in without_summary.topics_with_evidence)

    written = texts(details)
    topics = {**written.topics, first: TopicText(link, "More."), last: TopicText("Clear answers.", link)}
    kept = details.with_texts(replace(written, topics=topics))
    by_id = {item.topic_id: item for item in kept.topics}
    assert kept.summary == written.summary
    assert (by_id[first].explanation, by_id[first].improvement) == (None, "More.")
    assert (by_id[last].explanation, by_id[last].improvement) == ("Clear answers.", None)


def test_texts_must_cover_exactly_the_topics_with_evidence() -> None:
    _, details = build(sample_result())
    written = texts(details)
    without_one = dict(list(written.topics.items())[1:])
    with_unknown = {**written.topics, "cooking": TopicText("Good.", "More.")}

    for topics in (without_one, with_unknown):
        assert details.find_problem(replace(written, topics=topics), []) == "wrong_topics"


def test_leak_detection_ignores_common_words_and_the_words_of_the_person() -> None:
    reference = "Use a semaphore around the call and gather the tasks"

    assert has_reference_answer(f"Well, {reference.upper()}!", [reference], [])
    assert not has_reference_answer("Think about what happens around the call", [reference], [])
    assert not has_reference_answer("Anything", ["", "..."], [])
    assert not has_reference_answer("Are the calls serializables?", ["Serializable"], [])
    said = "I would use a semaphore around the call"
    assert not has_reference_answer("You use a semaphore around the call", [reference], [said])


def test_texts_and_quotes_stay_out_of_repr() -> None:
    _, details = build(sample_result())
    shown = repr((sample_result(), details, texts(details, "Secret summary", "Secret explanation")))

    assert "Secret" not in shown
    assert json.dumps(details.topics[0].evidence[0].quotes[0]) not in shown
    assert "bytecode" not in shown
