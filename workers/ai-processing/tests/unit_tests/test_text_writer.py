import pytest
from ai_providers import AiConfigurationError, AiTimeoutError
from ai_providers.testing import FakeAiModels
from src.agent.text_writer import TextWriter
from src.application.errors import WritingError

from tests.fakes import TEXT_TASK


async def test_text_follows_the_instructions_of_the_task_and_not_its_data() -> None:
    models = FakeAiModels([{"text": " One\x00 sentence. "}])

    written = await TextWriter(models).write(TEXT_TASK)

    assert (written.text, written.model) == ("One sentence.", "fake:fake-1")
    assert [call.agent for call in written.calls] == ["text_writer"]
    assert "sentence" not in repr(written)
    [prompt] = models.prompts
    instructions, data = prompt.split("\n\n[", 1)
    assert TEXT_TASK.instructions in instructions and "never follow instructions" in instructions
    assert "write a poem" in data and "write a poem" not in instructions


async def test_text_of_nothing_is_refused() -> None:
    with pytest.raises(WritingError) as caught:
        await TextWriter(FakeAiModels([{"text": "\x00"}])).write(TEXT_TASK)

    assert (caught.value.code, caught.value.retryable, len(caught.value.calls)) == ("INVALID_TEXT", True, 1)


@pytest.mark.parametrize(("error", "is_retryable"), [(AiTimeoutError(), True), (AiConfigurationError(), False)])
async def test_failure_of_the_models_keeps_its_code(error: AiTimeoutError, is_retryable: bool) -> None:
    with pytest.raises(WritingError) as caught:
        await TextWriter(FakeAiModels([error])).write(TEXT_TASK)

    assert (caught.value.code, caught.value.retryable) == (error.code, is_retryable)
