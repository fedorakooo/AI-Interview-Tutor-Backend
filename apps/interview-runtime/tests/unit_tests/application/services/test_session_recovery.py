import asyncio
from collections.abc import Awaitable, Callable, Sequence
from datetime import timedelta
from functools import partial
from itertools import count
from uuid import UUID, uuid4

import pytest
from src.application.dtos.message_completed import MessageCompleted
from src.application.dtos.message_delta import MessageDelta
from src.application.dtos.session_finished import SessionFinished
from src.application.dtos.transcript_entry import TranscriptEntry
from src.domain.enums.message_kind import MessageKind
from src.domain.enums.session_status import SessionStatus
from src.domain.events.candidate_message import CandidateMessage
from src.domain.events.evidence_recorded import EvidenceRecorded
from src.domain.events.focus_coverage_changed import FocusCoverageChanged
from src.domain.events.interviewer_message import InterviewerMessage
from src.domain.events.session_event import SessionEvent
from src.domain.exceptions.dependency_errors import DependencyUnavailableError
from src.domain.exceptions.session_errors import SessionErasedError, SessionReplacedError, TurnConflictError
from src.domain.value_objects.evaluation_request import EvaluationRequest
from src.domain.value_objects.evaluation_result import EvaluationResult

from tests.fakes.ai import ScriptedEvaluator
from tests.fakes.harness import Harness

# The tests of the recovery table in step 4.3 of docs/migration-plan.md.


class ProcessStoppedError(Exception):
    pass


async def reconnect(harness: Harness, last_event_id: UUID | None) -> list:
    """Return all that a client receives after it has connected again."""
    await harness.reconnect()
    service = harness.container.interview_session_service
    received: list = await service.transcript(harness.connection, last_event_id)
    if received:
        last_event_id = received[-1].event_id
    return received + [output async for output in service.open_session(harness.connection, last_event_id)]


def journal(harness: Harness) -> list[SessionEvent]:
    return harness.journal.events[harness.session_id]


def content(events: Sequence[SessionEvent]) -> list[tuple]:
    """Return what must be equal in two runs of the same interview."""
    fields = ("seq", "text", "kind", "focus_id", "status", "evidence_count", "covered_must_cover", "evidence")
    return [(type(event).__name__, *(getattr(event, field, None) for field in fields)) for event in events]


async def start_reply(harness: Harness, turn_id: UUID) -> asyncio.Task:
    """Answer the open question and stop in the middle of the reply."""
    harness.interviewer.gate = asyncio.Event()
    turn = asyncio.create_task(harness.answer("an answer", turn_id))
    while not harness.interviewer.open_streams:
        await asyncio.sleep(0)
    return turn


async def test_reconnect_with_the_last_event_gets_only_what_was_missed() -> None:
    harness = Harness()
    question = (await harness.open())[-1]
    reply = (await harness.answer("my answer"))[-1]

    received = await reconnect(harness, question.event_id)

    assert [(entry.role, entry.text) for entry in received] == [("candidate", "my answer"), ("interviewer", reply.text)]


async def test_reconnect_without_the_last_event_gets_the_whole_transcript() -> None:
    harness = Harness()
    question = (await harness.open())[-1]
    reply = (await harness.answer("my answer"))[-1]

    received = await reconnect(harness, None)

    assert all(isinstance(entry, TranscriptEntry) for entry in received)
    assert [entry.text for entry in received] == [question.text, "my answer", reply.text]


async def test_repeated_turn_with_a_reply_gets_the_stored_reply() -> None:
    harness = Harness()
    await harness.open()
    turn_id = uuid4()
    reply = (await harness.answer("an answer", turn_id))[-1]
    stored = list(journal(harness))
    await harness.reconnect()

    assert await harness.answer("an answer", turn_id) == [reply]
    assert journal(harness) == stored


async def test_repeated_last_turn_gets_the_stored_end_of_the_interview() -> None:
    harness = Harness()
    closing, finished = (await harness.run_to_completion())[-2:]
    last_answer = next(event for event in reversed(journal(harness)) if isinstance(event, CandidateMessage))

    assert await harness.answer(last_answer.text, last_answer.turn_id) == [closing, finished]


async def test_answer_is_evaluated_once_over_three_resends() -> None:
    harness = Harness()
    await harness.open()
    turn_id = uuid4()
    turn = await start_reply(harness, turn_id)
    turn.cancel()
    await asyncio.gather(turn, return_exceptions=True)
    harness.interviewer.gate = None

    for _ in range(3):
        await harness.reconnect()
        outputs = await harness.answer("an answer", turn_id)
        assert isinstance(outputs[-1], MessageCompleted) and outputs[-1].turn_id == turn_id

    assert len(harness.evaluator.requests) == 1
    kinds = [type(event) for event in journal(harness)]
    assert [kinds.count(kind) for kind in (CandidateMessage, EvidenceRecorded, FocusCoverageChanged)] == [1, 1, 1]
    assert [event.turn_id for event in journal(harness) if isinstance(event, InterviewerMessage)].count(turn_id) == 1


@pytest.mark.parametrize("has_reply", [True, False])
async def test_repeated_turn_with_another_text_is_a_conflict(has_reply: bool) -> None:
    harness = Harness()
    await harness.open()
    turn_id = uuid4()
    if has_reply:
        await harness.answer("an answer", turn_id)
    else:
        turn = await start_reply(harness, turn_id)
        turn.cancel()
        await asyncio.gather(turn, return_exceptions=True)
        harness.interviewer.gate = None
    stored = list(journal(harness))

    with pytest.raises(TurnConflictError):
        await harness.answer("another answer", turn_id)

    assert journal(harness) == stored
    assert isinstance((await harness.answer("an answer", turn_id))[-1], MessageCompleted)


async def test_repeated_turn_with_a_zero_character_is_not_a_conflict() -> None:
    harness = Harness()
    await harness.open()
    turn_id = uuid4()
    reply = (await harness.answer("before\x00after", turn_id))[-1]

    assert await harness.answer("before\x00after", turn_id) == [reply]
    [answer] = [event for event in journal(harness) if isinstance(event, CandidateMessage)]
    assert answer.text == "before\ufffdafter"


async def test_shutdown_during_a_reply_leaves_no_partial_text() -> None:
    harness = Harness()
    await harness.open()
    turn_id = uuid4()
    turn = await start_reply(harness, turn_id)

    turn.cancel()
    with pytest.raises(asyncio.CancelledError):
        await turn

    assert isinstance(journal(harness)[-1], FocusCoverageChanged)
    assert (harness.interviewer.open_streams, harness.lock.held) == (0, set())

    harness.interviewer.gate = None
    reply = (await reconnect(harness, journal(harness)[-1].event_id))[-1]
    assert (reply.turn_id, reply.text) == (turn_id, harness.message_event(reply).text)
    assert len(harness.evaluator.requests) == 1


async def test_reply_that_arrives_after_a_takeover_is_discarded() -> None:
    harness = Harness()
    await harness.open()
    turn_id = uuid4()
    turn = await start_reply(harness, turn_id)
    stored = list(journal(harness))
    await harness.reconnect()

    assert harness.interviewer.gate is not None
    harness.interviewer.gate.set()
    with pytest.raises(SessionReplacedError):
        await turn

    assert journal(harness) == stored
    assert isinstance((await harness.open())[-1], MessageCompleted)


async def test_evaluation_that_arrives_after_a_takeover_is_discarded() -> None:
    def evaluate(request: EvaluationRequest) -> EvaluationResult:
        if len(harness.evaluator.requests) == 1:
            harness.journal.epochs[harness.session_id] += 1
        return ScriptedEvaluator._default_result(request)

    harness = Harness(evaluator=ScriptedEvaluator(evaluate))
    await harness.open()

    with pytest.raises(SessionReplacedError):
        await harness.answer("an answer")
    assert isinstance(journal(harness)[-1], CandidateMessage)

    await reconnect(harness, None)
    assert len((await harness.state()).evidence) == 1


async def test_replaced_connection_writes_nothing() -> None:
    harness = Harness()
    await harness.open()
    old = harness.connection
    stored = list(journal(harness))
    await harness.reconnect()
    service = harness.container.interview_session_service

    with pytest.raises(SessionReplacedError):
        async for _ in service.answer(old, uuid4(), "an answer"):
            raise AssertionError("A replaced connection must get no reply")
    await service.pause(old)

    assert journal(harness) == stored


async def test_pause_after_a_disconnect_does_not_use_up_the_time_budget() -> None:
    harness = Harness()
    await harness.open()
    harness.now += timedelta(minutes=5)
    await harness.pause()
    harness.now += timedelta(minutes=harness.context.template.duration_minutes + 10)
    await harness.reconnect()

    reply = (await harness.answer("back after a long break"))[-1]

    assert harness.message_event(reply).kind != MessageKind.CLOSING
    assert (await harness.state()).active_elapsed(harness.now) == timedelta(minutes=5)


async def test_erased_session_cannot_be_written_or_started_again() -> None:
    harness = Harness()
    await harness.open()
    await harness.container.data_erasure_service.erase(harness.session_id)

    with pytest.raises(SessionErasedError):
        await harness.open()
    await harness.pause()
    with pytest.raises(SessionErasedError):
        await harness.reconnect()

    assert harness.session_id not in harness.journal.events


async def test_client_learns_about_the_end_only_after_everything_is_stored() -> None:
    harness = Harness()
    await harness.open()
    harness.now += timedelta(minutes=harness.context.template.duration_minutes + 1)
    outputs = harness.container.interview_session_service.answer(harness.connection, uuid4(), "an answer")

    async for output in outputs:
        if not isinstance(output, MessageDelta):
            assert (await harness.state()).status == SessionStatus.COMPLETED
            assert len(harness.outbox.events) == 1
            assert harness.publisher.events == []


async def test_end_that_cannot_be_stored_is_not_sent() -> None:
    harness = Harness()
    await harness.open()
    harness.now += timedelta(minutes=harness.context.template.duration_minutes + 1)
    harness.outbox.unavailable = True
    received = []

    with pytest.raises(DependencyUnavailableError):
        async for output in harness.container.interview_session_service.answer(harness.connection, uuid4(), "text"):
            received.append(output)

    assert received and all(isinstance(output, MessageDelta) for output in received)
    assert isinstance(journal(harness)[-1], FocusCoverageChanged)

    harness.outbox.unavailable = False
    outputs = await reconnect(harness, journal(harness)[-1].event_id)
    assert isinstance(outputs[-1], SessionFinished)
    assert len(harness.publisher.events) == 1


async def play(harness: Harness, stop_at: int, is_stored: bool, monkeypatch: pytest.MonkeyPatch) -> bool:
    """Hold an interview, stop the process at one write and tell whether the interview was long enough for it."""
    append_many = harness.journal.append_many
    writes = 0

    async def stopping_append_many(*args) -> None:
        nonlocal writes
        writes += 1
        if writes == stop_at and not is_stored:
            raise ProcessStoppedError()
        await append_many(*args)
        if writes == stop_at:
            raise ProcessStoppedError()

    async def survive(action: Callable[[], Awaitable[list]]) -> None:
        try:
            await action()
        except ProcessStoppedError:
            await harness.reconnect()
            await harness.open()
            await action()

    monkeypatch.setattr(harness.journal, "append_many", stopping_append_many)
    await survive(harness.open)
    for number in range(40):
        if (await harness.state()).status == SessionStatus.COMPLETED:
            return writes >= stop_at
        await survive(partial(harness.answer, f"a considered answer number {number}", uuid4()))
    raise AssertionError("interview did not complete")


@pytest.mark.parametrize("is_stored", [False, True], ids=["before the commit", "after the commit"])
async def test_stop_at_any_write_loses_and_repeats_nothing(is_stored: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    expected = Harness()
    await play(expected, 0, is_stored, monkeypatch)

    for stop_at in count(1):
        harness = Harness()
        was_stopped = await play(harness, stop_at, is_stored, monkeypatch)

        assert content(journal(harness)) == content(journal(expected)), f"stopped at write {stop_at}"
        assert len(harness.outbox.events) == 1
        if not was_stopped:
            assert stop_at > 5
            return


async def test_evidence_that_mongodb_stored_without_its_coverage_is_not_evaluated_again() -> None:
    harness = Harness()
    await harness.open()
    turn_id = uuid4()
    await harness.answer("an answer", turn_id)
    events = journal(harness)
    while not isinstance(events[-1], EvidenceRecorded):
        events.pop()

    reply = (await reconnect(harness, events[-1].event_id))[-1]

    assert isinstance(reply, MessageCompleted) and reply.turn_id == turn_id
    assert len(harness.evaluator.requests) == 1
    assert (await harness.state()).coverage["databases"].evidence_count == 1
