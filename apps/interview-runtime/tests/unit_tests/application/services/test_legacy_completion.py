import pytest
from src.application.dtos.message_completed import MessageCompleted
from src.application.services.completion_outbox_dispatcher import CompletionOutboxDispatcher
from src.domain.enums.completion_reason import CompletionReason
from src.domain.enums.cv_policy import CvPolicy
from src.domain.enums.message_kind import MessageKind
from src.domain.enums.session_status import SessionStatus
from src.domain.exceptions.interview_context_errors import InterviewNotReadyError
from src.domain.exceptions.session_errors import SessionCompletedError

from tests.fakes.harness import Harness


async def test_required_cv_that_is_missing_blocks_the_session() -> None:
    harness = Harness(CvPolicy.REQUIRED, cv=None)

    with pytest.raises(InterviewNotReadyError):
        await harness.open()
    assert harness.journal.events == {}


async def test_interview_runs_to_completion_and_publishes_the_event() -> None:
    harness = Harness()

    outputs = await harness.run_to_completion()

    state = await harness.state()
    assert state.status == SessionStatus.COMPLETED
    assert state.completion_reason == CompletionReason.QUESTION_BUDGET
    assert state.questions_asked == harness.context.template.question_count
    assert isinstance(outputs[-2], MessageCompleted)
    assert harness.message_event(outputs[-2]).kind == MessageKind.CLOSING

    [event] = harness.publisher.events
    assert event.session_id == harness.session_id
    assert event.report_reference.startswith("interview-report:")
    assert event.source_reference == harness.context.source_reference
    dumped = str(event)
    assert "Alex Candidate" not in dumped and "a considered answer" not in dumped


async def test_completed_session_rejects_answers_and_republishes_idempotently_on_open() -> None:
    harness = Harness()
    await harness.run_to_completion()

    with pytest.raises(SessionCompletedError):
        await harness.answer()
    assert await harness.open() == []

    assert len(harness.publisher.events) == 2
    assert harness.publisher.events[0].event_id == harness.publisher.events[1].event_id


async def test_publish_failure_does_not_fail_the_completed_interview() -> None:
    harness = Harness()
    harness.publisher.fail = True

    await harness.run_to_completion()

    assert (await harness.state()).status == SessionStatus.COMPLETED


async def test_completion_is_stored_durably_before_publishing_and_survives_a_broker_outage() -> None:
    harness = Harness()
    harness.publisher.fail = True

    await harness.run_to_completion()

    [event] = harness.outbox.events.values()
    assert harness.outbox.published == set() and harness.publisher.events == []
    assert [e.event_id for e in await harness.outbox.list_pending(10)] == [event.event_id]


async def test_the_dispatcher_publishes_pending_completions_once_the_broker_recovers() -> None:
    harness = Harness()
    harness.publisher.fail = True
    await harness.run_to_completion()
    dispatcher = CompletionOutboxDispatcher(harness.outbox, harness.publisher)

    assert await dispatcher.dispatch_once() == 0
    harness.publisher.fail = False
    assert await dispatcher.dispatch_once() == 0
    assert list(harness.outbox.postponed.values()) == ["ConnectionError"]
    harness.outbox.postponed.clear()
    assert await dispatcher.dispatch_once() == 1
    assert await dispatcher.dispatch_once() == 0
    assert len(harness.publisher.events) == 1 and await harness.outbox.list_pending(10) == []


async def test_a_published_completion_is_marked_and_not_retried() -> None:
    harness = Harness()

    await harness.run_to_completion()

    assert len(harness.outbox.published) == 1 and await harness.outbox.list_pending(10) == []


async def test_the_cv_is_fetched_once_per_session_service() -> None:
    harness = Harness()
    await harness.open()
    await harness.answer("first answer")
    await harness.answer("second answer")

    assert len(harness.cv_provider.requested) == 1


@pytest.mark.parametrize("kind", ["personal", "corporate"])
async def test_a_session_of_core_sends_nothing_to_the_old_consumer(kind: str) -> None:
    harness = Harness(kind=kind)

    await harness.run_to_completion()

    assert (await harness.state()).status == SessionStatus.COMPLETED
    assert harness.outbox.events == {} and harness.publisher.events == []
    assert harness.cv_provider.requested == []
