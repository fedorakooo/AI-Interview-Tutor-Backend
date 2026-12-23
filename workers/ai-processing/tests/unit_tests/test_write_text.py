import pytest
from shared_models.messaging import TextRequested
from src.application.errors import TaskGoneError, WritingError
from src.application.write_text import WriteText

from tests.fakes import CALL, TEXT_TASK, FakePublisher, FakeTextSource, FakeTextWriter

TASK = TextRequested(task_id=TEXT_TASK.task_id)


async def test_text_and_usage_are_published() -> None:
    publisher = FakePublisher()

    await WriteText(FakeTextSource(TEXT_TASK), FakeTextWriter(), publisher)(TASK, is_last_attempt=False)

    usage, completed = publisher.events
    assert [usage.event_type, completed.event_type] == ["model_usage.recorded", "text_task.completed"]
    assert {event.workspace_id for event in publisher.events} == {TEXT_TASK.workspace_id}
    # No interview is charged for it, only the cost of the workspace grows.
    assert (usage.payload.session_id, usage.payload.input_tokens, usage.payload.output_tokens) == (None, 100, 20)
    assert (completed.payload.task_id, completed.payload.text) == (TASK.task_id, "One sentence.")
    assert (completed.payload.prompt_version, completed.payload.model) == ("text-1", "openai:test")


async def test_text_that_nobody_needs_costs_nothing() -> None:
    publisher = FakePublisher()

    await WriteText(FakeTextSource(TaskGoneError()), FakeTextWriter(), publisher)(TASK, is_last_attempt=True)

    assert publisher.events == []


async def test_temporary_failure_is_raised_and_its_usage_is_kept() -> None:
    publisher = FakePublisher()
    writer = FakeTextWriter(WritingError("AI_TIMEOUT", retryable=True, calls=[CALL]))

    with pytest.raises(WritingError):
        await WriteText(FakeTextSource(TEXT_TASK), writer, publisher)(TASK, is_last_attempt=False)

    assert [event.event_type for event in publisher.events] == ["model_usage.recorded"]


@pytest.mark.parametrize(
    ("error", "code"),
    [(WritingError("AI_TIMEOUT", retryable=True), "AI_TIMEOUT"), (RuntimeError("secret text"), "TEXT_ERROR")],
)
async def test_failure_of_the_last_attempt_is_published(error: Exception, code: str) -> None:
    publisher = FakePublisher()

    with pytest.raises(type(error)):
        await WriteText(FakeTextSource(TEXT_TASK), FakeTextWriter(error), publisher)(TASK, is_last_attempt=True)

    [event] = publisher.events
    assert (event.event_type, event.payload.error_code) == ("text_task.failed", code)
    assert event.payload.task_id == TASK.task_id


async def test_final_failure_is_published_at_once_and_not_repeated() -> None:
    publisher = FakePublisher()
    writer = FakeTextWriter(WritingError("AI_CONFIGURATION", retryable=False))

    await WriteText(FakeTextSource(TEXT_TASK), writer, publisher)(TASK, is_last_attempt=False)

    assert [event.event_type for event in publisher.events] == ["text_task.failed"]
