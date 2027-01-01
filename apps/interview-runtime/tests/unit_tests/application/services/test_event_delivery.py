from datetime import timedelta

import pytest
from src.application.services.event_dispatcher import PUBLISHED_RETENTION, EventDispatcher
from src.domain.services.core_event_builder import CoreEventBuilder

from tests.fakes.harness import Harness


def dispatcher(harness: Harness) -> EventDispatcher:
    return EventDispatcher(harness.event_outbox, harness.stack.event_publisher, lambda: harness.now)


async def test_interview_goes_on_while_the_broker_is_down_and_the_events_come_later() -> None:
    harness = Harness(kind="personal")
    harness.stack.event_publisher.is_down = True

    await harness.run_to_completion()
    with pytest.raises(ConnectionError):
        await dispatcher(harness).dispatch_once()
    # An outage is not counted as an attempt, so nothing has to wait when it ends.
    assert harness.event_outbox.postponed == {}

    harness.stack.event_publisher.is_down = False
    assert await dispatcher(harness).dispatch_once() == 2
    assert await dispatcher(harness).dispatch_once() == 0
    types = [message.event_type for message in harness.stack.event_publisher.messages]
    assert types == ["interview.started", "interview.completed"]


async def test_event_that_no_queue_receives_waits_and_does_not_stop_the_others() -> None:
    harness = Harness(kind="personal")
    await harness.run_to_completion()
    harness.stack.event_publisher.unroutable = {"interview.started"}

    assert await dispatcher(harness).dispatch_once() == 1
    assert list(harness.event_outbox.postponed) == [1]

    harness.stack.event_publisher.unroutable = set()
    harness.event_outbox.postponed.clear()
    assert await dispatcher(harness).dispatch_once() == 1


async def test_only_old_published_events_are_deleted() -> None:
    harness = Harness(kind="personal")
    await harness.run_to_completion()
    await dispatcher(harness).dispatch_once()

    harness.now += PUBLISHED_RETENTION
    assert await dispatcher(harness).delete_old() == 0
    harness.now += timedelta(seconds=1)
    assert await dispatcher(harness).delete_old() == 2


async def test_events_carry_only_identifiers() -> None:
    harness = Harness(kind="personal")
    await harness.run_to_completion()
    await dispatcher(harness).dispatch_once()

    for message in harness.stack.event_publisher.messages:
        assert set(message.body["payload"]) <= {"session_id", "has_answers"}
        assert "a considered answer" not in str(message.body)


async def test_event_ids_depend_only_on_the_session_and_the_event() -> None:
    harness = Harness(kind="personal")
    context, now = harness.context, harness.now
    later = now + timedelta(hours=1)

    def build(at) -> list:
        return [
            *CoreEventBuilder.started(context, at),
            *CoreEventBuilder.completed(context, at, has_answers=True),
            *CoreEventBuilder.abandoned(context, at),
            *CoreEventBuilder.failed(context, at, "interviewer_unavailable"),
        ]

    ids = [event.event_id for event in build(now)]
    assert ids == [event.event_id for event in build(later)]
    assert len(set(ids)) == 4
    assert {event.correlation_id for event in build(now)} == {CoreEventBuilder.build_correlation_id(context.session_id)}
