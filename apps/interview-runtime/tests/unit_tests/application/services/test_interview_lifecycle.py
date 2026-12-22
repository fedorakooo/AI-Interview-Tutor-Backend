from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from src.application.dtos.session_finished import SessionFinished
from src.application.services.inactive_session_closer import INACTIVITY_LIMIT, InactiveSessionCloser
from src.application.services.reply_failure_handler import MAX_FAILED_REPLIES, MIN_FAILURE_PERIOD
from src.domain.enums.completion_reason import CompletionReason
from src.domain.enums.session_status import SessionStatus
from src.domain.events.candidate_message import CandidateMessage
from src.domain.events.interview_completed import InterviewCompleted
from src.domain.events.interview_failed import InterviewFailed
from src.domain.events.interview_started import InterviewStarted
from src.domain.events.session_event import SessionEvent
from src.domain.exceptions.dependency_errors import DependencyUnavailableError
from src.domain.exceptions.session_errors import (
    SessionAbandonedError,
    SessionCompletedError,
    SessionExpiredError,
    SessionFailedError,
    SessionReplacedError,
)

from tests.fakes.harness import Harness

CORE_KINDS = ["personal", "corporate"]


def closer(harness: Harness) -> InactiveSessionCloser:
    storage = harness.stack.storage
    return InactiveSessionCloser(storage.events, storage.activity, lambda: harness.now)


async def started_harness(kind: str = "personal") -> Harness:
    harness = Harness(kind=kind)
    await harness.open()
    await harness.answer()
    return harness


async def fail_replies(harness: Harness, times: int, step: timedelta) -> None:
    """Try the same turn again and again while the model is unavailable."""
    harness.interviewer.fail = True
    turn_id = uuid4()
    for _ in range(times):
        with pytest.raises(RuntimeError):
            await harness.answer("an answer", turn_id)
        harness.now += step


@pytest.mark.parametrize("kind", CORE_KINDS)
async def test_opened_page_reports_nothing_and_only_the_first_answer_starts_the_interview(kind: str) -> None:
    harness = Harness(kind=kind)
    await harness.open()
    await harness.reconnect()
    await harness.open()
    assert harness.core_events == []

    await harness.answer()
    harness.now += timedelta(minutes=1)
    await harness.answer()

    [event] = harness.event_outbox.events
    answer = next(e for e in harness.journal.events[harness.session_id] if isinstance(e, CandidateMessage))
    assert isinstance(event, InterviewStarted)
    assert (event.session_id, event.workspace_id) == (harness.session_id, harness.context.workspace_id)
    assert event.occurred_at == answer.occurred_at


async def test_first_answer_is_stored_together_with_its_event_or_not_at_all() -> None:
    harness = Harness(kind="personal")
    await harness.open()
    harness.event_outbox.unavailable = True

    with pytest.raises(DependencyUnavailableError):
        await harness.answer()

    assert not (await harness.state()).has_answers


async def test_repeated_first_answer_has_the_same_event() -> None:
    harness = Harness(kind="personal")
    await harness.open()
    turn_id = uuid4()

    await harness.answer("an answer", turn_id)
    await harness.answer("an answer", turn_id)

    assert harness.core_events == ["InterviewStarted"]


async def test_first_answer_after_the_deadline_is_refused_and_leaves_no_trace() -> None:
    harness = Harness(kind="personal")
    await harness.open()
    stored = list(harness.journal.events[harness.session_id])
    assert harness.context.start_deadline is not None
    harness.now = harness.context.start_deadline + timedelta(seconds=1)

    for refused in (harness.answer, harness.skip, harness.hint):
        with pytest.raises(SessionExpiredError):
            await refused()
    with pytest.raises(SessionExpiredError):
        await harness.open()

    assert harness.journal.events[harness.session_id] == stored
    assert harness.core_events == []


async def test_interview_that_started_in_time_goes_on_after_the_deadline() -> None:
    harness = Harness(kind="personal")
    assert harness.context.start_deadline is not None
    harness.now = harness.context.start_deadline - timedelta(minutes=1)
    await harness.open()
    harness.now = harness.context.start_deadline
    await harness.answer()

    harness.now += timedelta(minutes=5)
    await harness.answer()

    assert harness.core_events == ["InterviewStarted"]


async def test_session_that_opens_after_the_deadline_calls_no_model() -> None:
    harness = Harness(kind="personal")
    assert harness.context.start_deadline is not None
    harness.now = harness.context.start_deadline + timedelta(seconds=1)

    with pytest.raises(SessionExpiredError):
        await harness.open()

    assert harness.interviewer.requests == []
    assert harness.journal.events == {}


async def test_finished_interview_reports_its_completion_once() -> None:
    harness = Harness(kind="corporate")
    await harness.run_to_completion()
    await harness.open()

    assert harness.core_events == ["InterviewStarted", "InterviewCompleted"]
    completed = harness.event_outbox.events[-1]
    assert isinstance(completed, InterviewCompleted) and completed.has_answers
    assert harness.outbox.events == {}


async def test_old_path_reports_nothing_to_core() -> None:
    harness = Harness(kind="legacy")
    await harness.run_to_completion()

    assert harness.event_outbox.events == []
    assert len(harness.publisher.events) == 1


async def test_person_ends_the_interview_without_a_model_call() -> None:
    harness = await started_harness()
    calls = len(harness.interviewer.requests)

    [first] = await harness.end()
    [second] = await harness.end()

    state = await harness.state()
    assert isinstance(first, SessionFinished) and first == second
    assert (state.status, state.completion_reason) == (SessionStatus.COMPLETED, CompletionReason.CANDIDATE_ENDED)
    assert harness.core_events == ["InterviewStarted", "InterviewCompleted"]
    assert len(harness.interviewer.requests) == calls
    with pytest.raises(SessionCompletedError):
        await harness.answer()


async def test_end_before_the_first_answer_says_that_there_was_none() -> None:
    harness = Harness(kind="personal")
    await harness.open()

    await harness.end()

    [event] = harness.event_outbox.events
    assert isinstance(event, InterviewCompleted) and event.has_answers is False


async def test_end_after_a_failed_reply_keeps_the_evidence_of_the_last_answer() -> None:
    harness = Harness(kind="personal")
    await harness.open()
    harness.evaluator.fail = True
    await fail_replies(harness, 1, timedelta())
    evaluated = len(harness.evaluator.requests)

    await harness.end()

    state = await harness.state()
    assert state.status == SessionStatus.COMPLETED
    # The coverage of the topic was already stored, so the answer is not evaluated and paid for again.
    assert len(harness.evaluator.requests) == evaluated


async def test_session_fails_after_enough_attempts_and_enough_time() -> None:
    harness = Harness(kind="personal")
    await harness.open()
    await fail_replies(harness, MAX_FAILED_REPLIES - 1, MIN_FAILURE_PERIOD)

    with pytest.raises(SessionFailedError):
        await harness.open()

    assert (await harness.state()).status == SessionStatus.FAILED
    failed = harness.event_outbox.events[-1]
    assert isinstance(failed, InterviewFailed) and failed.error_code == "interviewer_unavailable"
    with pytest.raises(SessionFailedError):
        await harness.answer()
    with pytest.raises(SessionFailedError):
        await harness.open()
    assert harness.core_events == ["InterviewStarted", "InterviewFailed"]


async def test_many_attempts_in_a_short_outage_do_not_fail_the_session() -> None:
    harness = Harness(kind="personal")
    await harness.open()
    await fail_replies(harness, MAX_FAILED_REPLIES * 3, timedelta(seconds=10))

    harness.interviewer.fail = False
    await harness.open()

    assert (await harness.state()).status == SessionStatus.IN_PROGRESS
    assert harness.journal.rows[harness.session_id].reply_failures == 0


async def test_successful_reply_resets_the_count_of_failures() -> None:
    harness = Harness(kind="personal")
    await harness.open()
    for _ in range(MAX_FAILED_REPLIES):
        await fail_replies(harness, MAX_FAILED_REPLIES - 1, MIN_FAILURE_PERIOD / 2)
        harness.interviewer.fail = False
        await harness.open()

    assert harness.core_events == ["InterviewStarted"]


async def test_failed_evaluation_never_fails_the_session() -> None:
    harness = Harness(kind="personal")
    harness.evaluator.fail = True

    await harness.open()
    for _ in range(MAX_FAILED_REPLIES + 1):
        harness.now += MIN_FAILURE_PERIOD
        await harness.answer()

    assert (await harness.state()).status == SessionStatus.IN_PROGRESS


async def test_old_path_never_fails_a_session() -> None:
    harness = Harness(kind="legacy")
    await harness.open()

    await fail_replies(harness, MAX_FAILED_REPLIES * 2, MIN_FAILURE_PERIOD)

    assert (await harness.state()).status == SessionStatus.IN_PROGRESS


async def test_session_without_activity_is_abandoned() -> None:
    harness = await started_harness()
    await harness.pause()
    harness.now += INACTIVITY_LIMIT
    assert await closer(harness).close_once() == 0

    harness.now += timedelta(seconds=1)
    assert await closer(harness).close_once() == 1
    assert await closer(harness).close_once() == 0

    assert (await harness.state()).status == SessionStatus.ABANDONED
    assert harness.core_events == ["InterviewStarted", "InterviewAbandoned"]
    for refused in (harness.answer, harness.skip, harness.hint, harness.end, harness.open):
        with pytest.raises(SessionReplacedError):
            await refused()

    await harness.reconnect()
    for refused in (harness.answer, harness.skip, harness.hint, harness.end, harness.open):
        with pytest.raises(SessionAbandonedError):
            await refused()


async def test_return_of_the_person_starts_the_time_again() -> None:
    harness = await started_harness()
    harness.now += INACTIVITY_LIMIT
    await harness.reconnect()
    harness.now += timedelta(hours=1)

    assert await closer(harness).close_once() == 0
    assert await harness.answer()


async def test_connection_that_comes_during_the_closing_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    harness = await started_harness()
    harness.now += INACTIVITY_LIMIT * 2
    list_events = harness.journal.list_events

    async def list_after_a_new_connection(session_id: UUID) -> list[SessionEvent]:
        await harness.reconnect()
        return await list_events(session_id)

    with monkeypatch.context() as patch:
        patch.setattr(harness.journal, "list_events", list_after_a_new_connection)
        assert await closer(harness).close_once() == 0

    assert (await harness.state()).status == SessionStatus.IN_PROGRESS
    assert await harness.answer()


async def test_person_who_left_after_our_failure_gets_the_interview_back() -> None:
    harness = Harness(kind="personal")
    await harness.open()
    await fail_replies(harness, 1, INACTIVITY_LIMIT * 2)

    assert await closer(harness).close_once() == 1

    assert harness.core_events == ["InterviewStarted", "InterviewFailed"]


@pytest.mark.parametrize("kind", ["personal", "legacy"])
async def test_session_without_an_answer_or_of_the_old_path_is_not_closed_here(kind: str) -> None:
    harness = Harness(kind=kind)
    await harness.open()
    if kind == "legacy":
        await harness.answer()
    harness.now += INACTIVITY_LIMIT * 2

    assert await closer(harness).close_once() == 0
    assert harness.core_events == []


async def test_broken_session_does_not_keep_the_others_open() -> None:
    harness = await started_harness()
    broken_id = uuid4()
    await harness.journal.claim_epoch(broken_id)
    row = harness.journal.rows[broken_id]
    row.workspace_id, row.first_answer_at = uuid4(), harness.now
    row.updated_at = harness.now - timedelta(days=1)
    harness.now += INACTIVITY_LIMIT * 2

    assert await closer(harness).close_once() == 1
