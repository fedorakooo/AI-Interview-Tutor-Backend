from collections.abc import Callable
from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

import pytest
from src.application.dtos.message_completed import MessageCompleted
from src.application.dtos.message_delta import MessageDelta
from src.application.dtos.session_finished import SessionFinished
from src.application.dtos.transcript_entry import TranscriptEntry
from src.domain.enums.completion_reason import CompletionReason
from src.domain.enums.cv_policy import CvPolicy
from src.domain.enums.evidence_level import EvidenceLevel
from src.domain.enums.message_kind import MessageKind
from src.domain.enums.session_status import SessionStatus
from src.domain.events.candidate_message import CandidateMessage
from src.domain.events.focus_coverage_changed import FocusCoverageChanged
from src.domain.events.interviewer_message import InterviewerMessage
from src.domain.events.session_paused import SessionPaused
from src.domain.events.session_started import SessionStarted
from src.domain.exceptions.session_errors import (
    EmptyInterviewerMessageError,
    NoPendingQuestionError,
    SessionBusyError,
    SessionCompletedError,
)
from src.domain.value_objects.evaluation_result import EvaluationResult
from src.domain.value_objects.evidence_draft import EvidenceDraft

from tests.fakes.ai import ScriptedEvaluator
from tests.fakes.harness import TEST_CV, Harness
from tests.fakes.stack import FIXED_NOW

HarnessFactory = Callable[..., Harness]


@pytest.fixture(params=["personal", "corporate", "legacy"])
def new_harness(request: pytest.FixtureRequest) -> HarnessFactory:
    """The same engine tests run for every kind of session."""
    return lambda policy=CvPolicy.REQUIRED, **options: Harness(policy, kind=request.param, **options)


async def test_first_open_starts_session_and_streams_the_first_question(new_harness: HarnessFactory) -> None:
    harness = new_harness()

    outputs = await harness.open()

    deltas = [o for o in outputs if isinstance(o, MessageDelta)]
    message = outputs[-1]
    assert "".join(d.delta for d in deltas) == message.text
    assert isinstance(message, MessageCompleted)
    stored = harness.message_event(message)
    assert (stored.kind, stored.focus_id, stored.custom_question_index) == (MessageKind.QUESTION, "databases", 0)
    state = await harness.state()
    assert state.cv_attached is True
    assert harness.interviewer.requests[0].cv == TEST_CV


async def test_open_is_idempotent_while_a_question_is_pending(new_harness: HarnessFactory) -> None:
    harness = new_harness()
    await harness.open()

    assert await harness.open() == []
    assert len(harness.interviewer.requests) == 1


async def test_open_delivers_messages_stored_after_the_transcript_was_read(new_harness: HarnessFactory) -> None:
    harness = new_harness()
    question = (await harness.open())[-1]
    reply = (await harness.answer("my answer"))[-1]

    outputs = await harness.open(last_event_id=question.event_id)

    assert [(o.role, o.text) for o in outputs] == [("candidate", "my answer"), ("interviewer", reply.text)]
    assert outputs[-1].event_id == reply.event_id


async def test_no_cv_policy_starts_with_an_uncounted_intro(new_harness: HarnessFactory) -> None:
    harness = new_harness(CvPolicy.NONE, cv=None)

    intro = (await harness.open())[-1]
    await harness.answer("I have three years of Python experience")

    state = await harness.state()
    assert harness.message_event(intro).kind == MessageKind.INTRO
    assert harness.evaluator.requests == []
    assert state.cv_attached is False
    assert state.questions_asked == 1
    assert state.evidence == []


async def test_answer_is_evaluated_and_evidence_and_coverage_are_journaled(new_harness: HarnessFactory) -> None:
    harness = new_harness()
    await harness.open()

    turn_id = uuid4()
    outputs = await harness.answer("First I would run EXPLAIN ANALYZE on the query", turn_id)

    state = await harness.state()
    answer = next(e for e in harness.journal.events[harness.session_id] if isinstance(e, CandidateMessage))
    assert harness.evaluator.requests[0].operation_id == str(answer.event_id)
    assert harness.interviewer.requests[-1].operation_id == str(turn_id)
    assert harness.message_event(outputs[-1]).kind in (MessageKind.QUESTION, MessageKind.FOLLOW_UP)
    assert harness.evaluator.requests[0].target_focus.id == "databases"
    assert len(state.evidence) == 1
    assert state.evidence[0].quotes[0].text == "First I woul"
    assert state.coverage["databases"].evidence_count == 1
    assert state.coverage["databases"].covered_must_cover == ("indexes",)


async def test_quote_that_is_not_in_the_answer_is_dropped(new_harness: HarnessFactory) -> None:
    evaluator = ScriptedEvaluator(
        lambda request: EvaluationResult(
            answer_was_complete=True,
            evidence=(
                EvidenceDraft(
                    focus_id=request.target_focus.id,
                    level=EvidenceLevel.STRONG,
                    quotes=("text the candidate never wrote",),
                    reasoning="Hallucinated quote.",
                ),
            ),
        )
    )
    harness = new_harness(evaluator=evaluator)
    await harness.open()

    await harness.answer("a short answer")

    state = await harness.state()
    assert state.evidence == []
    assert state.coverage["databases"].evidence_count == 0


async def test_evaluator_failure_does_not_lose_the_turn(new_harness: HarnessFactory) -> None:
    harness = new_harness()
    harness.evaluator.fail = True
    await harness.open()

    outputs = await harness.answer()

    assert isinstance(outputs[-1], MessageCompleted)
    assert (await harness.state()).evidence == []


async def test_repeated_turn_id_replays_the_reply_without_a_new_evaluation(new_harness: HarnessFactory) -> None:
    harness = new_harness()
    await harness.open()
    turn_id = uuid4()
    first = await harness.answer("an answer", turn_id)

    replay = await harness.answer("an answer", turn_id)

    assert replay == [first[-1]]
    assert len(harness.evaluator.requests) == 1
    assert len([e for e in harness.journal.events[harness.session_id] if isinstance(e, CandidateMessage)]) == 1


async def test_answer_stored_before_a_crash_is_continued(new_harness: HarnessFactory) -> None:
    harness = new_harness()
    await harness.open()
    turn_id = uuid4()
    state = await harness.state()
    await harness.journal.append(
        CandidateMessage(
            event_id=uuid4(),
            session_id=harness.session_id,
            seq=state.last_seq + 1,
            occurred_at=FIXED_NOW,
            turn_id=turn_id,
            text="answer written before the crash",
        )
    )

    outputs = await harness.answer("answer written before the crash", turn_id)

    assert isinstance(outputs[-1], MessageCompleted)
    assert len(harness.evaluator.requests) == 1


def crash_on_first_coverage(harness: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    append = harness.journal.append
    crashed = False

    async def crashing_append(event) -> None:
        nonlocal crashed
        if isinstance(event, FocusCoverageChanged) and not crashed:
            crashed = True
            raise RuntimeError("process crashed")
        await append(event)

    monkeypatch.setattr(harness.journal, "append", crashing_append)


def coverage_events(harness: Harness) -> list[FocusCoverageChanged]:
    return [e for e in harness.journal.events[harness.session_id] if isinstance(e, FocusCoverageChanged)]


async def test_retry_after_a_crash_between_evidence_and_coverage_records_the_coverage(
    monkeypatch: pytest.MonkeyPatch,
    new_harness: HarnessFactory,
) -> None:
    harness = new_harness()
    await harness.open()
    crash_on_first_coverage(harness, monkeypatch)
    turn_id = uuid4()
    with pytest.raises(RuntimeError):
        await harness.answer("an answer", turn_id)
    assert len((await harness.state()).evidence) == 1
    assert coverage_events(harness) == []

    outputs = await harness.answer("an answer", turn_id)

    state = await harness.state()
    assert isinstance(outputs[-1], MessageCompleted)
    assert len(harness.evaluator.requests) == 1
    assert len(state.evidence) == 1
    assert [e.focus_id for e in coverage_events(harness)] == ["databases"]
    assert state.coverage["databases"].evidence_count == 1


async def test_reconnect_after_a_crash_between_evidence_and_coverage_recovers_the_turn(
    monkeypatch: pytest.MonkeyPatch,
    new_harness: HarnessFactory,
) -> None:
    harness = new_harness()
    await harness.open()
    crash_on_first_coverage(harness, monkeypatch)
    turn_id = uuid4()
    with pytest.raises(RuntimeError):
        await harness.answer("an answer", turn_id)

    outputs = await harness.open()

    state = await harness.state()
    assert isinstance(outputs[-1], MessageCompleted)
    assert outputs[-1].turn_id == turn_id
    assert len(harness.evaluator.requests) == 1
    assert [e.focus_id for e in coverage_events(harness)] == ["databases"]
    assert state.coverage["databases"].evidence_count == 1


async def test_reconnect_after_a_crash_before_evidence_evaluates_the_stored_answer(new_harness: HarnessFactory) -> None:
    harness = new_harness()
    await harness.open()
    turn_id = uuid4()
    state = await harness.state()
    await harness.journal.append(
        CandidateMessage(
            event_id=uuid4(),
            session_id=harness.session_id,
            seq=state.last_seq + 1,
            occurred_at=FIXED_NOW,
            turn_id=turn_id,
            text="answer written before the crash",
        )
    )

    outputs = await harness.open()

    assert isinstance(outputs[-1], MessageCompleted)
    assert outputs[-1].turn_id == turn_id
    assert len(harness.evaluator.requests) == 1
    assert len((await harness.state()).evidence) == 1


async def test_answer_before_the_session_starts_is_rejected(new_harness: HarnessFactory) -> None:
    harness = new_harness()

    with pytest.raises(NoPendingQuestionError):
        await harness.answer()


async def test_second_answer_to_the_same_question_is_rejected(new_harness: HarnessFactory) -> None:
    context = new_harness().context
    harness = new_harness(context=replace(context, template=replace(context.template, custom_questions=())))
    await harness.open()
    harness.interviewer.empty = True

    with pytest.raises(EmptyInterviewerMessageError):
        await harness.answer("first answer")
    with pytest.raises(NoPendingQuestionError):
        await harness.answer("second answer")


async def test_busy_session_rejects_the_turn(new_harness: HarnessFactory) -> None:
    harness = new_harness()
    await harness.open()
    harness.lock.held.add(harness.session_id)

    with pytest.raises(SessionBusyError):
        await harness.answer()


async def test_time_budget_ends_the_interview(new_harness: HarnessFactory) -> None:
    harness = new_harness()
    await harness.open()
    harness.now += timedelta(minutes=harness.context.template.duration_minutes + 1)

    outputs = await harness.answer()

    assert isinstance(outputs[-1], SessionFinished)
    assert (await harness.state()).completion_reason == CompletionReason.TIME_BUDGET


async def test_disconnect_pauses_only_a_running_session(new_harness: HarnessFactory) -> None:
    harness = new_harness()
    token = await harness.container.interview_session_service.register_connection(harness.connection)
    await harness.container.interview_session_service.pause(harness.connection, token)
    assert harness.journal.events == {}

    token = await harness.container.interview_session_service.register_connection(harness.connection)
    await harness.open()
    await harness.container.interview_session_service.pause(harness.connection, token)
    await harness.container.interview_session_service.pause(harness.connection, token)

    events = harness.journal.events[harness.session_id]
    assert len([e for e in events if isinstance(e, SessionPaused)]) == 1
    assert (await harness.state()).status == SessionStatus.PAUSED


async def test_a_superseded_connection_does_not_pause_the_resumed_session(new_harness: HarnessFactory) -> None:
    harness = new_harness()
    old_token = await harness.container.interview_session_service.register_connection(harness.connection)
    await harness.open()
    new_token = await harness.container.interview_session_service.register_connection(harness.connection)

    await harness.container.interview_session_service.pause(harness.connection, old_token)

    assert (await harness.state()).status == SessionStatus.IN_PROGRESS
    await harness.container.interview_session_service.pause(harness.connection, new_token)
    assert (await harness.state()).status == SessionStatus.PAUSED


async def test_resumed_session_continues_after_a_pause(new_harness: HarnessFactory) -> None:
    harness = new_harness()
    token = await harness.container.interview_session_service.register_connection(harness.connection)
    await harness.open()
    await harness.container.interview_session_service.pause(harness.connection, token)

    outputs = await harness.answer("answer after reconnecting")

    assert isinstance(outputs[-1], MessageCompleted)
    assert (await harness.state()).status == SessionStatus.IN_PROGRESS


async def test_time_spent_disconnected_does_not_use_up_the_time_budget(new_harness: HarnessFactory) -> None:
    harness = new_harness()
    token = await harness.container.interview_session_service.register_connection(harness.connection)
    await harness.open()
    harness.now += timedelta(minutes=5)
    await harness.container.interview_session_service.pause(harness.connection, token)
    harness.now += timedelta(minutes=harness.context.template.duration_minutes + 10)

    outputs = await harness.answer("back after a long break")

    assert isinstance(outputs[-1], MessageCompleted)
    assert harness.message_event(outputs[-1]).kind != MessageKind.CLOSING


async def test_transcript_lists_visible_entries_after_the_last_known_event(new_harness: HarnessFactory) -> None:
    harness = new_harness()
    await harness.open()
    first = (await harness.answer("an answer"))[-1]
    service = harness.container.interview_session_service

    entries = await service.transcript(harness.connection, None)
    later = await service.transcript(harness.connection, first.event_id)

    roles = [entry.role if isinstance(entry, TranscriptEntry) else None for entry in entries]
    assert roles == ["interviewer", "candidate", "interviewer"]
    assert later == []
    assert await service.transcript(harness.connection, uuid4()) == entries


async def test_reopening_after_a_crash_between_closing_and_completion_completes_without_a_second_closing(
    new_harness: HarnessFactory,
) -> None:
    harness = new_harness()
    await harness.run_to_completion()
    events = harness.journal.events[harness.session_id]
    closing = events[-2]
    assert isinstance(closing, InterviewerMessage) and closing.kind == MessageKind.CLOSING
    events.pop()
    harness.publisher.events.clear()

    outputs = await harness.open()

    journal = harness.journal.events[harness.session_id]
    assert [e.kind for e in journal if isinstance(e, InterviewerMessage)].count(MessageKind.CLOSING) == 1
    assert isinstance(outputs[0], MessageCompleted) and outputs[0].event_id == closing.event_id
    assert isinstance(outputs[-1], SessionFinished)
    assert (await harness.state()).status == SessionStatus.COMPLETED
    assert len(harness.publisher.events) == (0 if harness.context.source_reference is None else 1)


async def test_a_reply_that_is_closed_midway_closes_the_model_stream_and_frees_the_session(
    new_harness: HarnessFactory,
) -> None:
    harness = new_harness()
    await harness.open()
    outputs = harness.container.interview_session_service.answer(harness.connection, uuid4(), "an answer")
    assert isinstance(await anext(outputs), MessageDelta)
    assert (harness.interviewer.open_streams, len(harness.lock.held)) == (1, 1)

    await outputs.aclose()

    assert (harness.interviewer.open_streams, len(harness.lock.held)) == (0, 0)


async def test_completed_session_rejects_answers(new_harness: HarnessFactory) -> None:
    harness = new_harness()

    outputs = await harness.run_to_completion()

    state = await harness.state()
    assert (state.status, state.completion_reason) == (SessionStatus.COMPLETED, CompletionReason.QUESTION_BUDGET)
    assert state.questions_asked == harness.context.template.question_count
    assert harness.message_event(outputs[-2]).kind == MessageKind.CLOSING
    with pytest.raises(SessionCompletedError):
        await harness.answer()
    assert await harness.open() == []


async def test_start_stores_the_whole_context_in_the_journal(new_harness: HarnessFactory) -> None:
    harness = new_harness()

    await harness.open()

    [started, *_] = harness.journal.events[harness.session_id]
    assert isinstance(started, SessionStarted)
    assert started.context == replace(harness.context, cv=TEST_CV, cv_reference=None)


async def test_template_change_after_the_start_does_not_reach_the_running_session(new_harness: HarnessFactory) -> None:
    harness = new_harness()
    await harness.open()
    template = harness.context.template
    changed = replace(
        template,
        brief="Another brief",
        custom_questions=(),
        criteria=tuple(replace(focus, guidance="Another rubric") for focus in template.criteria),
    )
    changed_context = replace(harness.context, template=changed, template_version=99, cv=None, cv_reference=uuid4())
    harness.connection = replace(harness.connection, context=changed_context)

    await harness.answer("first answer")
    await harness.answer("second answer")

    assert {request.template for request in harness.evaluator.requests} == {template}
    assert all(request.template == template for request in harness.interviewer.requests)
    assert all(request.cv == TEST_CV for request in harness.interviewer.requests)


async def test_journal_without_a_context_continues_with_the_fetched_one(new_harness: HarnessFactory) -> None:
    harness = new_harness()
    await harness.open()
    events = harness.journal.events[harness.session_id]
    started = events[0]
    assert isinstance(started, SessionStarted)
    events[0] = replace(started, context=None)

    outputs = await harness.answer("an answer")

    assert isinstance(outputs[-1], MessageCompleted)
    assert harness.interviewer.requests[-1].cv == TEST_CV
