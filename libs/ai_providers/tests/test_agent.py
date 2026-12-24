import asyncio
import json
import logging
import traceback

import pytest
from ai_providers import (
    AiAgent,
    AiConfigurationError,
    AiError,
    AiModels,
    AiOutputError,
    AiProviderSettings,
    AiQuotaExceededError,
    AiRateLimitError,
    AiRequestRejectedError,
    AiTimeoutError,
    AiUnavailableError,
    CallOutcome,
    ModelCall,
    OutputMode,
)
from ai_providers.testing import FakeUsageRecorder
from pydantic import BaseModel

from tests.conftest import (
    CHAT,
    GEMINI,
    RESPONSES,
    Reply,
    StubProvider,
    chat_reply,
    error_reply,
    gemini_reply,
    stream_reply,
    tool_reply,
)

SECRET = "the candidate wrote this"
PRIMARY_AND_FALLBACK = "openai-chat:gpt-4o-mini,google:gemini-2.0-flash"


class Answer(BaseModel):
    text: str


def build_agent(specs: str, settings: AiProviderSettings) -> tuple[AiAgent[None, Answer], FakeUsageRecorder]:
    recorder = FakeUsageRecorder()
    agent = AiAgent(
        AiModels(specs, settings, recorder),
        name="tester",
        instructions="Answer.",
        output_type=Answer,
        temperature=0.2,
        output_mode=OutputMode.JSON_SCHEMA,
        output_retries=0,
    )
    return agent, recorder


def build_text_agent(specs: str, settings: AiProviderSettings) -> tuple[AiAgent[None, str], FakeUsageRecorder]:
    recorder = FakeUsageRecorder()
    models = AiModels(specs, settings, recorder)
    return AiAgent(models, name="tester", instructions="Talk.", output_type=str, temperature=0.6), recorder


async def test_a_run_returns_the_output_and_its_usage(provider: StubProvider, settings: AiProviderSettings) -> None:
    provider.add(CHAT, chat_reply('{"text": "yes"}'))
    agent, recorder = build_agent("openai-chat:gpt-4o-mini", settings)

    result = await agent.run("Question", operation_id="operation-1")

    assert result.output == Answer(text="yes")
    (call,) = result.calls
    assert (call.operation_id, call.agent, call.provider, call.model) == (
        "operation-1",
        "tester",
        "openai",
        "gpt-4o-mini",
    )
    assert (call.outcome, call.input_tokens, call.output_tokens) == (CallOutcome.COMPLETED, 11, 7)
    assert call.duration_ms >= 0
    assert recorder.calls == [call]


@pytest.mark.parametrize(
    ("spec", "path", "reply", "tokens"),
    [
        ("openrouter:openai/gpt-4o-mini", CHAT, chat_reply('{"text": "yes"}'), (11, 7)),
        ("openrouter:some-vendor/some-model", CHAT, chat_reply('{"text": "yes"}'), (11, 7)),
        ("google:gemini-2.0-flash", GEMINI, gemini_reply('{"text": "yes"}'), (13, 5)),
    ],
)
async def test_other_providers_return_structured_output(
    provider: StubProvider,
    settings: AiProviderSettings,
    spec: str,
    path: str,
    reply: Reply,
    tokens: tuple[int, int],
) -> None:
    provider.add(path, reply)
    agent, _ = build_agent(spec, settings)

    result = await agent.run("Question")

    assert result.output == Answer(text="yes")
    assert (result.calls[0].input_tokens, result.calls[0].output_tokens) == tokens


@pytest.mark.parametrize("model", ["anthropic/claude-haiku-5.5", "openai/gpt-4o-mini"])
async def test_tool_mode_never_sends_a_schema_that_the_provider_compiles(
    provider: StubProvider, settings: AiProviderSettings, model: str
) -> None:
    provider.add(CHAT, tool_reply("final_result", '{"text": "yes"}'))
    models = AiModels(f"openrouter:{model}", settings, FakeUsageRecorder())
    agent: AiAgent[None, Answer] = AiAgent(
        models, name="tester", instructions="Answer.", output_type=Answer, temperature=0.2
    )

    assert (await agent.run("Question")).output == Answer(text="yes")

    [(_, body)] = provider.requests
    assert "response_format" not in body
    [tool] = body["tools"]
    assert not tool["function"].get("strict")


@pytest.mark.parametrize("is_zdr", [False, True])
@pytest.mark.parametrize(
    "specs", ["openrouter:openai/gpt-4o-mini", "openai-chat:gpt-4o-mini,openrouter:openai/gpt-4o-mini"]
)
async def test_openrouter_is_told_how_to_treat_the_data(
    provider: StubProvider, settings: AiProviderSettings, specs: str, is_zdr: bool
) -> None:
    if "," in specs:
        provider.add(CHAT, error_reply(503))
    provider.add(CHAT, chat_reply('{"text": "yes"}'))
    agent, _ = build_agent(specs, settings.model_copy(update={"openrouter_zdr": is_zdr}))

    await agent.run("Question")

    *others, (_, body) = provider.requests
    assert body["provider"] == ({"data_collection": "deny", "zdr": True} if is_zdr else {"data_collection": "deny"})
    assert all("provider" not in other for _, other in others)


async def test_a_streamed_text_is_routed_in_the_same_way(provider: StubProvider, settings: AiProviderSettings) -> None:
    provider.add(CHAT, error_reply(400))
    agent, _ = build_text_agent("openrouter:openai/gpt-4o-mini", settings)

    with pytest.raises(AiRequestRejectedError):
        async with agent.stream_text("Question") as deltas:
            assert [delta async for delta in deltas] == []

    assert provider.requests[0][1]["provider"] == {"data_collection": "deny"}


async def test_the_fallback_answers_and_both_calls_are_recorded(
    provider: StubProvider, settings: AiProviderSettings
) -> None:
    provider.add(CHAT, error_reply(503))
    provider.add(GEMINI, gemini_reply('{"text": "from the fallback"}'))
    agent, recorder = build_agent(PRIMARY_AND_FALLBACK, settings)

    result = await agent.run("Question", operation_id="operation-1")

    assert result.output == Answer(text="from the fallback")
    assert [(call.provider, call.outcome, call.error, call.input_tokens) for call in result.calls] == [
        ("openai", CallOutcome.FAILED, "AI_UNAVAILABLE", None),
        ("google", CallOutcome.COMPLETED, None, 13),
    ]
    assert {call.operation_id for call in result.calls} == {"operation-1"}
    assert recorder.calls == list(result.calls)


@pytest.mark.parametrize(
    ("reply", "error_class", "retryable"),
    [
        (error_reply(429), AiRateLimitError, True),
        (error_reply(429, code="insufficient_quota"), AiQuotaExceededError, False),
        (error_reply(500), AiUnavailableError, True),
        (error_reply(503), AiUnavailableError, True),
        (error_reply(401), AiConfigurationError, False),
        (error_reply(404), AiConfigurationError, False),
        # The words of the message must not matter.
        (error_reply(400, "rate limit of tokens per request"), AiRequestRejectedError, False),
        (chat_reply('{"other": 1}'), AiOutputError, False),
        (chat_reply("not json"), AiOutputError, False),
    ],
)
async def test_errors_are_classified_by_type(
    provider: StubProvider,
    settings: AiProviderSettings,
    reply: Reply,
    error_class: type[AiError],
    retryable: bool,
) -> None:
    provider.add(CHAT, reply)
    agent, _ = build_agent("openai-chat:gpt-4o-mini", settings)

    with pytest.raises(AiError) as caught:
        await agent.run("Question")

    assert type(caught.value) is error_class
    assert caught.value.retryable is retryable
    assert len(caught.value.calls) == 1


async def test_a_google_rate_limit_has_the_same_class(provider: StubProvider, settings: AiProviderSettings) -> None:
    provider.add(GEMINI, Reply({"error": {"code": 429, "message": "stub", "status": "RESOURCE_EXHAUSTED"}}, 429))
    agent, _ = build_agent("google:gemini-2.0-flash", settings)

    with pytest.raises(AiRateLimitError):
        await agent.run("Question")


async def test_an_unreachable_provider_is_unavailable(settings: AiProviderSettings) -> None:
    settings.openai_base_url = "http://127.0.0.1:1/v1"
    agent, _ = build_agent("openai-chat:gpt-4o-mini", settings)

    with pytest.raises(AiUnavailableError):
        await agent.run("Question")


@pytest.mark.parametrize("limit", ["ai_attempt_timeout_seconds", "ai_call_timeout_seconds"])
async def test_a_slow_provider_times_out(provider: StubProvider, settings: AiProviderSettings, limit: str) -> None:
    setattr(settings, limit, 0.2)
    slow = chat_reply('{"text": "late"}')
    slow.delay = 1.0
    provider.add(CHAT, slow)
    agent, _ = build_agent("openai-chat:gpt-4o-mini", settings)

    with pytest.raises(AiTimeoutError) as caught:
        await agent.run("Question")

    assert caught.value.calls[0].error == "AI_TIMEOUT"


async def test_temporary_errors_are_retried(provider: StubProvider, settings: AiProviderSettings) -> None:
    settings.ai_max_retries = 1
    provider.add(CHAT, error_reply(500), chat_reply('{"text": "yes"}'))
    agent, _ = build_agent("openai-chat:gpt-4o-mini", settings)

    result = await agent.run("Question")

    assert result.output == Answer(text="yes")
    assert len(provider.requests) == 2
    assert len(result.calls) == 1


async def test_when_every_model_fails_the_temporary_error_is_raised(
    provider: StubProvider, settings: AiProviderSettings
) -> None:
    provider.add(CHAT, error_reply(429))
    provider.add(GEMINI, error_reply(400))
    agent, _ = build_agent(PRIMARY_AND_FALLBACK, settings)

    with pytest.raises(AiRateLimitError) as caught:
        await agent.run("Question")

    assert [call.error for call in caught.value.calls] == ["AI_RATE_LIMIT", "AI_REQUEST_REJECTED"]


@pytest.mark.parametrize("reply", [error_reply(400, SECRET), chat_reply(json.dumps({"other": SECRET}))])
async def test_errors_and_logs_do_not_quote_requests_or_replies(
    provider: StubProvider, settings: AiProviderSettings, caplog: pytest.LogCaptureFixture, reply: Reply
) -> None:
    provider.add(CHAT, reply)
    agent = AiAgent(
        AiModels("openai-chat:gpt-4o-mini", settings),
        name="tester",
        instructions="Answer.",
        output_type=Answer,
        temperature=0.2,
        output_mode=OutputMode.JSON_SCHEMA,
        output_retries=0,
    )

    with caplog.at_level(logging.INFO), pytest.raises(AiError) as caught:
        await agent.run(f"Question: {SECRET}", operation_id="operation-1")

    assert SECRET not in "".join(traceback.format_exception(caught.value))
    assert SECRET not in caplog.text
    assert "operation_id=operation-1 agent=tester provider=openai model=gpt-4o-mini" in caplog.text


async def collect(agent: AiAgent[None, str], received: list[str]) -> None:
    async with agent.stream_text("Say something") as stream:
        async for delta in stream:
            received.append(delta)


async def test_a_stream_gives_the_text_and_its_usage(provider: StubProvider, settings: AiProviderSettings) -> None:
    provider.add(RESPONSES, stream_reply("Hello", " there"))
    agent, _ = build_text_agent("openai:gpt-4o-mini", settings)

    async with agent.stream_text("Say something", operation_id="operation-1") as stream:
        text = "".join([delta async for delta in stream])

    assert text == "Hello there"
    (call,) = stream.calls
    assert (call.operation_id, call.outcome, call.input_tokens, call.output_tokens) == (
        "operation-1",
        CallOutcome.COMPLETED,
        17,
        3,
    )


async def test_a_stream_passes_every_part_on_at_once(provider: StubProvider, settings: AiProviderSettings) -> None:
    provider.add(RESPONSES, stream_reply("Hello", " there"))
    agent, _ = build_text_agent("openai:gpt-4o-mini", settings)

    async with agent.stream_text("Say something") as stream:
        parts = [delta async for delta in stream]

    assert parts == ["Hello", " there"]


@pytest.mark.parametrize(
    "failure",
    [error_reply(429), stream_reply(failure="rate_limit_exceeded"), stream_reply(broken=True)],
    ids=["before the stream", "after the stream is open", "connection lost before the first text"],
)
async def test_a_stream_falls_back_before_the_first_text(
    provider: StubProvider, settings: AiProviderSettings, failure: Reply
) -> None:
    provider.add(RESPONSES, failure, stream_reply("Hello", " there"))
    agent, recorder = build_text_agent("openai:gpt-4o-mini,openai:gpt-4o", settings)
    received: list[str] = []

    await collect(agent, received)

    assert "".join(received) == "Hello there"
    assert [(call.model, call.outcome) for call in recorder.calls] == [
        ("gpt-4o-mini", CallOutcome.FAILED),
        ("gpt-4o", CallOutcome.COMPLETED),
    ]


@pytest.mark.parametrize("failure", [stream_reply("Hello", failure="server_error"), stream_reply("Hello", broken=True)])
async def test_a_stream_that_fails_midway_is_not_repeated(
    provider: StubProvider, settings: AiProviderSettings, failure: Reply
) -> None:
    provider.add(RESPONSES, failure, stream_reply("Hello", " there"))
    agent, recorder = build_text_agent("openai:gpt-4o-mini,openai:gpt-4o", settings)
    received: list[str] = []

    with pytest.raises(AiUnavailableError):
        await collect(agent, received)

    assert "".join(received) in ("", "Hello")
    assert len(provider.requests) == 1
    assert [call.outcome for call in recorder.calls] == [CallOutcome.FAILED]


async def test_a_stream_without_a_first_text_in_time_falls_back(
    provider: StubProvider, settings: AiProviderSettings
) -> None:
    settings.ai_first_token_timeout_seconds = 0.2
    slow = stream_reply("late")
    slow.delay = 1.0
    provider.add(RESPONSES, slow, stream_reply("Hello"))
    agent, recorder = build_text_agent("openai:gpt-4o-mini,openai:gpt-4o", settings)
    received: list[str] = []

    await collect(agent, received)

    assert received == ["Hello"]
    assert recorder.calls[0].error == "AI_TIMEOUT"


async def test_a_cancelled_stream_is_recorded(provider: StubProvider, settings: AiProviderSettings) -> None:
    slow = stream_reply("late")
    slow.delay = 1.0
    provider.add(RESPONSES, slow)
    agent, recorder = build_text_agent("openai:gpt-4o-mini", settings)

    task = asyncio.create_task(collect(agent, []))
    await asyncio.sleep(0.3)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert [call.outcome for call in recorder.calls] == [CallOutcome.CANCELLED]


async def test_a_cancelled_run_leaves_its_calls_to_the_caller(
    provider: StubProvider, settings: AiProviderSettings
) -> None:
    slow = chat_reply('{"text": "late"}')
    slow.delay = 1.0
    provider.add(CHAT, slow)
    agent, _ = build_agent("openai-chat:gpt-4o-mini", settings)
    calls: list[ModelCall] = []

    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0.3):
            await agent.run("Question", calls=calls)

    assert [(call.model, call.outcome) for call in calls] == [("gpt-4o-mini", CallOutcome.CANCELLED)]


async def test_an_error_of_the_consumer_is_not_translated(provider: StubProvider, settings: AiProviderSettings) -> None:
    provider.add(RESPONSES, stream_reply("Hello"))
    agent, _ = build_text_agent("openai:gpt-4o-mini", settings)

    with pytest.raises(KeyError):
        async with agent.stream_text("Say something") as stream:
            async for _ in stream:
                raise KeyError("consumer")
