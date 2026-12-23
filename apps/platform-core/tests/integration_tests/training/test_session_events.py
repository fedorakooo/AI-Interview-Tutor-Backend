import asyncio
import itertools
import logging
from collections.abc import AsyncIterator, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from aio_pika import Message
from aio_pika.abc import AbstractChannel
from shared_models.messaging.delayed_retry import RejectedMessageError
from shared_models.messaging.envelope import EventEnvelope
from shared_models.messaging.interview_events import (
    InterviewAbandoned,
    InterviewAbandonedPayload,
    InterviewCompleted,
    InterviewCompletedPayload,
    InterviewFailed,
    InterviewFailedPayload,
    InterviewStarted,
    InterviewStartedPayload,
    ModelUsageRecorded,
    ModelUsageRecordedPayload,
)

from platform_core.config import Settings
from platform_core.platform.messaging.broker import BrokerConnection
from platform_core.platform.messaging.consumer import EventConsumer
from platform_core.platform.messaging.outbox import EVENTS_EXCHANGE
from tests.integration_tests.messaging.conftest import wait_until
from tests.integration_tests.training.conftest import LATE, Interviews
from tests.integration_tests.training.test_sessions import CHOICE, prepare

type Event = EventEnvelope[Any]


def started(session_id: str, at: datetime) -> Event:
    return InterviewStarted(payload=InterviewStartedPayload(session_id=UUID(session_id)), occurred_at=at)


def ended(session_id: str, outcome: str, at: datetime, *, has_answers: bool = True) -> Event:
    found = UUID(session_id)
    if outcome == "completed":
        payload = InterviewCompletedPayload(session_id=found, has_answers=has_answers)
        return InterviewCompleted(payload=payload, occurred_at=at)
    if outcome == "abandoned":
        return InterviewAbandoned(payload=InterviewAbandonedPayload(session_id=found), occurred_at=at)
    return InterviewFailed(payload=InterviewFailedPayload(session_id=found, error_code="x"), occurred_at=at)


def usage(
    session_id: str | None, workspace_id: str, at: datetime, input_tokens: int | None, output_tokens: int
) -> Event:
    return ModelUsageRecorded(
        workspace_id=UUID(workspace_id),
        occurred_at=at,
        payload=ModelUsageRecordedPayload(
            session_id=UUID(session_id) if session_id else None,
            agent="interviewer",
            provider="openai",
            model="gpt-4o-mini",
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        ),
    )


async def ledger(interviews: Interviews, workspace_id: str) -> Sequence[Any]:
    return await interviews.query(
        "SELECT kind, interviews, input_tokens, output_tokens, operation_id FROM credit_ledger"
        " WHERE workspace_id = :id ORDER BY id",
        id=UUID(workspace_id),
    )


@pytest.mark.parametrize(("outcome", "expected"), [("completed", (1, 0)), ("abandoned", (1, 0)), ("failed", (0, 0))])
async def test_every_order_and_repeat_gives_the_same_state(
    interviews: Interviews, outcome: str, expected: tuple[int, int]
) -> None:
    states = set()
    for number, order in enumerate(itertools.permutations(range(4))):
        # A fixed width, because the phone number is made from the name and must be unique.
        person, personal, version = await prepare(interviews, f"person{number:02d}")
        session_id = await interviews.started(personal, person, version, **CHOICE)
        now = datetime.now(UTC)
        start, end = started(session_id, now), ended(session_id, outcome, now + timedelta(minutes=10))
        # Both messages come twice.
        await interviews.handle(*([start, start, end, end][index] for index in order))

        [row] = await interviews.query(
            "SELECT status, started_at = :start AS is_start_kept, finished_at = :finish AS is_end_kept"
            " FROM interview_sessions WHERE id = :id",
            id=UUID(session_id),
            start=start.occurred_at,
            finish=end.occurred_at,
        )
        states.add((row.status, row.is_start_kept, row.is_end_kept, await interviews.counters(personal)))

    assert states == {(outcome, True, True, expected)}


async def test_session_that_was_only_opened_is_not_charged(interviews: Interviews) -> None:
    robin, personal, version = await prepare(interviews)
    session_id = await interviews.started(personal, robin, version, **CHOICE)

    assert (await interviews.context(session_id)).status_code == 200

    assert await interviews.counters(personal) == (0, 1)


async def test_start_after_the_deadline_is_not_charged(interviews: Interviews) -> None:
    robin, personal, version = await prepare(interviews)
    session_id = await interviews.started(personal, robin, version, **CHOICE)

    await interviews.handle(started(session_id, datetime.now(UTC) + timedelta(minutes=31)))

    assert await interviews.status(session_id) == "created"
    assert await interviews.counters(personal) == (0, 1)


@pytest.mark.parametrize("is_start_first", [True, False])
async def test_messages_that_come_after_the_expiry_charge_once(interviews: Interviews, is_start_first: bool) -> None:
    robin, personal, version = await prepare(interviews)
    session_id = await interviews.started(personal, robin, version, **CHOICE)
    now = datetime.now(UTC)
    interviews.now = now + LATE
    assert await interviews.expire() == 1
    events = [started(session_id, now), ended(session_id, "completed", now + timedelta(minutes=50))]

    await interviews.handle(*(events if is_start_first else reversed(events)))

    assert await interviews.status(session_id) == "completed"
    assert await interviews.counters(personal) == (1, 0)


async def test_interview_that_ended_without_an_answer_is_given_back(interviews: Interviews) -> None:
    robin, personal, version = await prepare(interviews)
    session_id = await interviews.started(personal, robin, version, **CHOICE)
    event = ended(session_id, "completed", datetime.now(UTC), has_answers=False)

    await interviews.handle(event, event)

    assert await interviews.status(session_id) == "completed"
    assert await interviews.counters(personal) == (0, 0)
    await interviews.started(personal, robin, version, **CHOICE)


async def test_charge_and_refund_are_in_the_ledger_once(interviews: Interviews) -> None:
    robin, personal, version = await prepare(interviews)
    session_id = await interviews.started(personal, robin, version, **CHOICE)
    now = datetime.now(UTC)
    start, failure = started(session_id, now), ended(session_id, "failed", now)

    await interviews.handle(start, start, failure, failure, start)

    entries = [(row.kind, row.interviews) for row in await ledger(interviews, personal)]
    assert entries == [("interview_settled", 1), ("interview_refunded", -1)]


async def test_messages_about_an_erased_account_change_only_the_session(interviews: Interviews) -> None:
    owner, _, version = await prepare(interviews, "alice")
    acme = await interviews.organization(owner)
    await interviews.allow_self_training(acme, owner)
    robin = await interviews.join(acme, owner, "robin")
    session_id = await interviews.started(acme, robin, version, **CHOICE)
    assert (await robin.request("DELETE", "/user/me/")).status_code == 204
    now = datetime.now(UTC)

    await interviews.handle(started(session_id, now), ended(session_id, "abandoned", now))

    assert await interviews.status(session_id) == "abandoned"
    assert await interviews.counters(acme) == (1, 0)


async def test_unknown_session_and_missing_reservation_are_only_logged(
    interviews: Interviews, caplog: pytest.LogCaptureFixture
) -> None:
    robin, personal, version = await prepare(interviews)
    now, unknown = datetime.now(UTC), str(uuid4())
    broken = await interviews.started(personal, robin, version, **CHOICE)
    await interviews.query("DELETE FROM usage_reservations WHERE operation_id = :id", id=UUID(broken))

    with caplog.at_level(logging.WARNING):
        await interviews.handle(
            *(ended(unknown, outcome, now) for outcome in ("completed", "abandoned", "failed")),
            started(unknown, now),
            started(broken, now),
            ended(broken, "failed", now),
        )

    assert await interviews.status(broken) == "failed"
    assert unknown in caplog.text and broken in caplog.text


async def test_usage_of_every_call_is_stored_once_with_its_interview(interviews: Interviews) -> None:
    robin, personal, version = await prepare(interviews)
    session_id = await interviews.started(personal, robin, version, **CHOICE)
    now = datetime.now(UTC)
    calls = [usage(session_id, personal, now, *tokens) for tokens in ((100, 20), (100, 20), (None, 5))]

    await interviews.handle(*calls, *calls)

    rows = await ledger(interviews, personal)
    assert [(row.kind, row.input_tokens, row.output_tokens) for row in rows] == [
        ("model_usage", 100, 20),
        ("model_usage", 100, 20),
        ("model_usage", None, 5),
    ]
    assert {str(row.operation_id) for row in rows} == {session_id}


async def test_usage_without_a_workspace_is_rejected(interviews: Interviews) -> None:
    event = usage(str(uuid4()), str(uuid4()), datetime.now(UTC), 1, 1).model_copy(update={"workspace_id": None})

    with pytest.raises(RejectedMessageError):
        await interviews.handle(event)


@pytest_asyncio.fixture
async def broker(settings: Settings) -> AsyncIterator[BrokerConnection]:
    broker = BrokerConnection(settings.rabbitmq)
    yield broker
    await broker.close()


@pytest_asyncio.fixture
async def channel(broker: BrokerConnection) -> AbstractChannel:
    return await (await broker.get()).channel(on_return_raises=True)


async def test_queue_delivers_to_the_handlers_and_a_broken_message_goes_to_the_dead_letters(
    interviews: Interviews, broker: BrokerConnection, channel: AbstractChannel
) -> None:
    robin, personal, version = await prepare(interviews)
    session_id = await interviews.started(personal, robin, version, **CHOICE)
    queue_name = f"test.{uuid4().hex[:8]}.interview-events"
    consumer = EventConsumer(interviews.events.subscription(queue_name), broker, interviews.unit_of_work)
    await consumer.declare(channel)
    exchange = await channel.get_exchange(EVENTS_EXCHANGE)
    broken = b'{"event_type": "interview.started", "payload": {}}'
    start = started(session_id, datetime.now(UTC))
    # The messages wait in the queue until the consumer starts, as they do while Core is stopped.
    for body in (broken, start.model_dump_json().encode(), start.model_dump_json().encode()):
        await exchange.publish(Message(body), routing_key="interview.started")

    running = asyncio.create_task(consumer.consume())
    try:

        async def is_handled() -> bool:
            return await interviews.status(session_id) == "in_progress"

        await wait_until(is_handled)
        dead_letters = await channel.get_queue(f"{queue_name}.dlq")
        message = await dead_letters.get(no_ack=True)
    finally:
        running.cancel()
        await asyncio.gather(running, return_exceptions=True)
        for ending in ("", ".dlq", ".retry.10000ms", ".retry.60000ms", ".retry.300000ms"):
            await channel.queue_delete(queue_name + ending)

    assert message is not None and message.headers["x-dead-letter-reason"] == "invalid_format"
    assert await interviews.counters(personal) == (1, 0)


async def test_model_usage_outside_an_interview_charges_nobody(interviews: Interviews) -> None:
    _, personal, _ = await prepare(interviews)

    await interviews.handle(usage(None, personal, datetime.now(UTC), 1000, 100))

    [entry] = await ledger(interviews, personal)
    assert (entry.kind, entry.interviews, entry.input_tokens, entry.operation_id) == ("model_usage", 0, 1000, None)
    assert await interviews.counters(personal) == (0, 0)
