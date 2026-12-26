from unittest.mock import AsyncMock

import pytest
from shared_models.messaging import ReportTextsRequested
from src.application.errors import ReportGoneError, ReportTextsError
from src.application.write_report_texts import WriteReportTexts

from tests.fakes import CALL, TEXTS, FakePublisher, FakeSource, FakeWriter, make_report

REPORT = make_report()
TASK = ReportTextsRequested(assessment_id=REPORT.assessment_id)
NAMES = ["model_usage.recorded", "report_texts.completed"]


async def test_texts_and_usage_are_published() -> None:
    publisher = FakePublisher()

    await WriteReportTexts(FakeSource(REPORT), FakeWriter(), publisher)(TASK, is_last_attempt=False)

    usage, completed = publisher.events
    assert [usage.event_type, completed.event_type] == NAMES
    assert {event.workspace_id for event in publisher.events} == {REPORT.workspace_id}
    assert (usage.payload.session_id, usage.payload.agent) == (REPORT.session_id, "report_writer")
    assert (usage.payload.input_tokens, usage.payload.output_tokens) == (100, 20)
    assert completed.correlation_id == completed.payload.assessment_id == REPORT.assessment_id
    assert completed.payload.texts == TEXTS
    assert (completed.payload.prompt_version, completed.payload.model) == ("report-texts-1", "openai:test")


async def test_report_that_needs_no_texts_costs_nothing() -> None:
    publisher, writer = FakePublisher(), FakeWriter()

    await WriteReportTexts(FakeSource(ReportGoneError()), writer, publisher)(TASK, is_last_attempt=True)

    assert (publisher.events, writer.call_count) == ([], 0)


async def test_temporary_failure_is_raised_and_its_usage_is_kept() -> None:
    publisher = FakePublisher()
    writer = FakeWriter(ReportTextsError("AI_TIMEOUT", retryable=True, calls=[CALL]))

    with pytest.raises(ReportTextsError):
        await WriteReportTexts(FakeSource(REPORT), writer, publisher)(TASK, is_last_attempt=False)

    assert [event.event_type for event in publisher.events] == ["model_usage.recorded"]


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (ReportTextsError("AI_TIMEOUT", retryable=True), "AI_TIMEOUT"),
        (RuntimeError("secret text"), "REPORT_TEXTS_ERROR"),
    ],
)
async def test_failure_of_the_last_attempt_is_published(error: Exception, code: str) -> None:
    publisher = FakePublisher()

    with pytest.raises(type(error)):
        await WriteReportTexts(FakeSource(REPORT), FakeWriter(error), publisher)(TASK, is_last_attempt=True)

    [event] = publisher.events
    assert (event.event_type, event.payload.error_code) == ("report_texts.failed", code)
    assert event.payload.assessment_id == REPORT.assessment_id


async def test_final_failure_is_published_at_once_and_not_repeated() -> None:
    publisher = FakePublisher()
    writer = FakeWriter(ReportTextsError("AI_CONFIGURATION", retryable=False))

    await WriteReportTexts(FakeSource(REPORT), writer, publisher)(TASK, is_last_attempt=False)

    assert [event.event_type for event in publisher.events] == ["report_texts.failed"]


async def test_broker_failure_repeats_the_task() -> None:
    with pytest.raises(ConnectionError):
        await WriteReportTexts(FakeSource(REPORT), FakeWriter(), FakePublisher(ConnectionError()))(
            TASK, is_last_attempt=False
        )


async def test_usage_publish_error_does_not_report_a_failed_generation_on_last_attempt() -> None:
    publisher = FakePublisher()
    publish = AsyncMock(side_effect=[ConnectionError(), None])
    publisher.publish = publish

    with pytest.raises(ConnectionError):
        await WriteReportTexts(FakeSource(REPORT), FakeWriter(), publisher)(TASK, is_last_attempt=True)

    assert [attempt.args[0].event_type for attempt in publish.await_args_list] == ["model_usage.recorded"]
