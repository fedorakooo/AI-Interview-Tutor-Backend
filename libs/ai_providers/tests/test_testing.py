import pytest
from ai_providers import AiAgent, AiRateLimitError, AiTimeoutError, CallOutcome, OutputMode
from ai_providers.testing import FakeAiModels
from pydantic import BaseModel


class Answer(BaseModel):
    text: str


def agent_of(models: FakeAiModels, output_type: type, mode: OutputMode = OutputMode.TOOL) -> AiAgent:
    return AiAgent(
        models, name="tester", instructions="Rules.", output_type=output_type, temperature=0, output_mode=mode
    )


@pytest.mark.parametrize("mode", list(OutputMode))
async def test_structured_replies_pass_through_the_real_agent(mode: OutputMode) -> None:
    models = FakeAiModels([{"text": "one"}, Answer(text="two")])
    agent = agent_of(models, Answer, mode)

    assert (await agent.run("First")).output == Answer(text="one")
    assert (await agent.run("Second")).output == Answer(text="two")
    assert "Rules." in models.prompts[0] and "First" in models.prompts[0]


async def test_an_invalid_reply_is_asked_for_again() -> None:
    models = FakeAiModels([{"wrong": 1}, {"text": "right"}])

    result = await agent_of(models, Answer).run("Question")

    assert result.output == Answer(text="right")
    assert len(result.calls) == 2


async def test_an_error_moves_the_run_to_the_fallback_script() -> None:
    models = FakeAiModels([AiRateLimitError()], ["fine"])

    result = await agent_of(models, str).run("Question")

    assert result.output == "fine"
    assert [(call.model, call.outcome, call.error) for call in models.recorder.calls] == [
        ("fake-1", CallOutcome.FAILED, "AI_RATE_LIMIT"),
        ("fake-2", CallOutcome.COMPLETED, None),
    ]


async def test_a_streamed_reply_can_fail_midway() -> None:
    models = FakeAiModels([["Hel", "lo", AiTimeoutError()]], [["again"]])
    received = []

    with pytest.raises(AiTimeoutError):
        async with agent_of(models, str).stream_text("Question") as stream:
            async for delta in stream:
                received.append(delta)

    assert "again" not in received
