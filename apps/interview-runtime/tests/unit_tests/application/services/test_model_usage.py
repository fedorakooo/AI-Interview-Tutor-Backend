import asyncio
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from ai_providers import AiRateLimitError, CallOutcome, ModelCall
from ai_providers.testing import FakeAiModels
from src.agents.hint_writer.agent import HintWriter
from src.agents.interviewer.agent import InterviewerAgent
from src.agents.usage.usage_recorder import UsageRecorder
from src.application.services.model_usage_writer import ModelUsageWriter
from src.domain.enums.cv_policy import CvPolicy
from src.domain.events.model_usage_recorded import ModelUsageRecorded
from src.domain.exceptions.dependency_errors import DependencyUnavailableError
from src.domain.value_objects.ask_intro import AskIntro
from src.domain.value_objects.hint_request import HintRequest
from src.domain.value_objects.interviewer_request import InterviewerRequest
from src.domain.value_objects.model_operation import ModelOperation

from tests.fakes.builders import build_template
from tests.fakes.repositories import InMemoryEventOutboxRepository, InMemoryPendingModelUsage

NOW = datetime(2026, 11, 2, 10, 0, tzinfo=UTC)
OPERATION = ModelOperation(session_id=uuid4(), workspace_id=uuid4(), step_id=uuid4())


def model_call(operation_id: str = OPERATION.id, input_tokens: int | None = 10) -> ModelCall:
    return ModelCall(
        operation_id=operation_id,
        agent="interviewer",
        provider="openai",
        model="gpt-4o-mini",
        outcome=CallOutcome.COMPLETED,
        duration_ms=100,
        input_tokens=input_tokens,
        output_tokens=input_tokens,
    )


@pytest.fixture
def outbox() -> InMemoryEventOutboxRepository:
    return InMemoryEventOutboxRepository()


@pytest.fixture
def pending() -> InMemoryPendingModelUsage:
    return InMemoryPendingModelUsage()


@pytest.fixture
def writer(outbox: InMemoryEventOutboxRepository, pending: InMemoryPendingModelUsage) -> ModelUsageWriter:
    return ModelUsageWriter(outbox, pending)


@pytest.fixture
def recorder(writer: ModelUsageWriter) -> UsageRecorder:
    return UsageRecorder(writer, lambda: NOW)


def usage(outbox: InMemoryEventOutboxRepository) -> list[ModelUsageRecorded]:
    return [event for event in outbox.events if isinstance(event, ModelUsageRecorded)]


def test_operation_id_names_the_session_and_its_workspace() -> None:
    assert ModelOperation.parse(OPERATION.id) == OPERATION
    assert ModelOperation.parse(str(uuid4())) is None


async def test_every_call_is_stored_also_with_the_same_operation(
    recorder: UsageRecorder, writer: ModelUsageWriter, outbox: InMemoryEventOutboxRepository
) -> None:
    for input_tokens in (10, 10, None):
        recorder.record(model_call(input_tokens=input_tokens))

    await writer.flush()
    await writer.flush()

    assert [event.input_tokens for event in usage(outbox)] == [10, 10, None]
    assert {(e.session_id, e.workspace_id) for e in usage(outbox)} == {(OPERATION.session_id, OPERATION.workspace_id)}


async def test_call_without_a_session_is_only_logged(
    recorder: UsageRecorder, writer: ModelUsageWriter, outbox: InMemoryEventOutboxRepository
) -> None:
    recorder.record(model_call(str(uuid4())))
    await writer.flush()

    assert outbox.events == []


async def test_usage_waits_for_the_database_and_is_stored_once(
    recorder: UsageRecorder, writer: ModelUsageWriter, outbox: InMemoryEventOutboxRepository
) -> None:
    outbox.unavailable = True
    recorder.record(model_call())
    with pytest.raises(DependencyUnavailableError):
        await writer.flush()

    outbox.unavailable = False
    await writer.stop()

    assert len(usage(outbox)) == 1


async def test_shutdown_preserves_all_batches_until_the_outbox_commits(
    recorder: UsageRecorder,
    writer: ModelUsageWriter,
    outbox: InMemoryEventOutboxRepository,
    pending: InMemoryPendingModelUsage,
) -> None:
    outbox.unavailable = True
    for tokens in range(201):
        recorder.record(model_call(input_tokens=tokens))
    await writer.stop()
    restarted = ModelUsageWriter(outbox, pending)
    with pytest.raises(DependencyUnavailableError):
        await restarted.recover()

    outbox.unavailable = False
    await restarted.recover()
    assert {event.input_tokens for event in usage(outbox)} == set(range(201))
    assert not pending.events


async def test_shutdown_reports_a_double_outage_and_keeps_unstored_calls_for_retry(
    recorder: UsageRecorder,
    writer: ModelUsageWriter,
    outbox: InMemoryEventOutboxRepository,
    pending: InMemoryPendingModelUsage,
) -> None:
    outbox.unavailable = pending.fail_save = True
    recorder.record(model_call())
    with pytest.raises(DependencyUnavailableError):
        await writer.stop()
    outbox.unavailable = False
    await writer.stop()
    assert len(usage(outbox)) == 1


async def test_interrupted_recovery_reuses_the_original_event_id(
    recorder: UsageRecorder,
    writer: ModelUsageWriter,
    outbox: InMemoryEventOutboxRepository,
    pending: InMemoryPendingModelUsage,
) -> None:
    outbox.unavailable = True
    recorder.record(model_call())
    await writer.stop()
    outbox.unavailable = False
    pending.fail_remove = True
    with pytest.raises(DependencyUnavailableError):
        await ModelUsageWriter(outbox, pending).recover()
    assert len(usage(outbox)) == 1

    pending.fail_remove = False
    await ModelUsageWriter(outbox, pending).recover()
    assert len(usage(outbox)) == 1
    assert not pending.events


async def test_running_writer_stores_a_call_at_once(
    recorder: UsageRecorder, writer: ModelUsageWriter, outbox: InMemoryEventOutboxRepository
) -> None:
    writer.start()
    recorder.record(model_call())
    async with asyncio.timeout(5):
        while not outbox.events:
            await asyncio.sleep(0)
    await writer.stop()

    assert len(usage(outbox)) == 1


async def test_fallback_and_an_interrupted_reply_are_recorded_too(
    recorder: UsageRecorder, writer: ModelUsageWriter, outbox: InMemoryEventOutboxRepository
) -> None:
    models = FakeAiModels([AiRateLimitError()], [["Tell me ", "more."]])
    # FakeAiModels has its own recorder. The agents read this attribute for every call.
    models.recorder = recorder  # type: ignore[assignment]
    request = InterviewerRequest(
        template=build_template(CvPolicy.REQUIRED), action=AskIntro(), focus=None, operation_id=OPERATION.id
    )

    stream = InterviewerAgent(models).stream_message(request)
    await anext(stream)
    # A takeover closes the stream, and the text is thrown away.
    await stream.aclose()
    await writer.flush()

    assert [event.model for event in usage(outbox)] == ["fake-1", "fake-2"]


async def test_hint_is_recorded(
    recorder: UsageRecorder, writer: ModelUsageWriter, outbox: InMemoryEventOutboxRepository
) -> None:
    models = FakeAiModels(["Start with the plan."])
    models.recorder = recorder  # type: ignore[assignment]

    await HintWriter(models).write(HintRequest("en", "SQL", "middle", "Why is it slow?", OPERATION.id))
    await writer.flush()

    assert [event.agent for event in usage(outbox)] == ["hint_writer"]
