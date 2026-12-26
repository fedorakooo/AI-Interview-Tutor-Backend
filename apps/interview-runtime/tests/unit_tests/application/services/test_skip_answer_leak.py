from collections.abc import AsyncGenerator
from dataclasses import replace
from uuid import uuid4

import pytest
from src.application.dtos.message_completed import MessageCompleted
from src.application.dtos.message_delta import MessageDelta
from src.application.dtos.session_finished import SessionFinished
from src.domain.services.answer_leak_detector import AnswerLeakDetector
from src.domain.value_objects.interviewer_request import InterviewerRequest

from tests.fakes.builders import build_context
from tests.fakes.harness import TEST_CV, Harness


@pytest.mark.parametrize("closing", [False, True])
async def test_skip_filters_a_reference_split_across_deltas_before_streaming_or_storing(
    monkeypatch: pytest.MonkeyPatch, closing: bool
) -> None:
    context = build_context(kind="personal", cv=TEST_CV)
    if closing:
        context = replace(context, template=replace(context.template, question_count=1))
    harness = Harness(kind="personal", context=context)
    await harness.open()
    reference = context.template.custom_questions[0].reference_answer
    assert reference

    async def leak(request: InterviewerRequest) -> AsyncGenerator[str, None]:
        yield reference[: len(reference) // 2]
        yield reference[len(reference) // 2 :]

    monkeypatch.setattr(harness.interviewer, "stream_message", leak)
    turn_id = uuid4()
    outputs = await harness.skip(turn_id)
    [reply] = [output for output in outputs if isinstance(output, MessageCompleted)]
    streamed = "".join(output.delta for output in outputs if isinstance(output, MessageDelta))
    assert streamed == reply.text == harness.message_event(reply).text
    assert streamed and not AnswerLeakDetector.has_leak(streamed, [reference])
    assert isinstance(outputs[-1], SessionFinished) == closing
    assert (await harness.skip(turn_id))[0] == reply


async def test_safe_reply_after_skip_is_preserved() -> None:
    harness = Harness(kind="personal")
    await harness.open()
    outputs = await harness.skip()
    reply = outputs[-1]
    assert isinstance(reply, MessageCompleted)
    assert reply.text.startswith("Question about ")
    assert "".join(output.delta for output in outputs if isinstance(output, MessageDelta)) == reply.text
