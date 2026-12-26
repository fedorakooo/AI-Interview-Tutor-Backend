import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import timedelta
from uuid import UUID

import aio_pika
import pytest
from contracts.messaging.delayed_retry import MESSAGE_LIFETIME, RejectedMessageError
from contracts.messaging.envelope import EventEnvelope

from platform_core.config import Settings
from platform_core.main import create_app
from platform_core.platform.background import BackgroundTask
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.platform.messaging.broker import BrokerConnection
from platform_core.platform.messaging.consumer import EventConsumer, EventHandler, Subscription
from platform_core.platform.messaging.dispatcher import OutboxDispatcher
from tests.integration_tests.messaging.conftest import SHORT_DELAYS, OrderPlaced, Orders, Rabbit, wait_until
from tests.integration_tests.tcp_proxy import TcpProxy


@asynccontextmanager
async def running(orders: Orders, broker: BrokerConnection, *subscriptions: Subscription) -> AsyncIterator[None]:
    """Run the consumers together with a dispatcher, as the application does."""
    consumers = [EventConsumer(item, broker, orders.unit_of_work) for item in subscriptions]
    # The tests look into the queues right away, so the queues must exist before the tasks start.
    async with (await broker.get()).channel() as channel:
        for consumer in consumers:
            await consumer.declare(channel)
    dispatcher = OutboxDispatcher(orders.session_factory, broker, consumers)
    tasks = [BackgroundTask(item.queue_name, item.consume, 0.05) for item in consumers]
    tasks.append(BackgroundTask("dispatcher", dispatcher.dispatch, 0.05))
    for task in tasks:
        task.start()
    try:
        yield
    finally:
        for task in tasks:
            await task.stop()


async def wait_for_effects(orders: Orders, effect: str, *events: EventEnvelope[OrderPlaced]) -> None:
    expected = [event.payload.order_id for event in events]

    async def arrived() -> bool:
        return await orders.effects(effect) == expected

    await wait_until(arrived)


async def test_two_consumers_receive_the_same_event(orders: Orders, rabbit: Rabbit, broker: BrokerConnection) -> None:
    event = rabbit.event()
    async with running(
        orders,
        broker,
        orders.subscription(rabbit.name("billing"), rabbit.event_type, "billing"),
        orders.subscription(rabbit.name("training"), rabbit.event_type, "training"),
    ):
        await orders.place(event)
        await wait_for_effects(orders, "billing", event)
        await wait_for_effects(orders, "training", event)


@pytest.mark.parametrize(
    "broken",
    [
        b"not json",
        b"\xff\xfe",
        b"{}",
        b'{"event_type": "%(type)s", "payload": {"order_id": "robin@example.com"}}',
        b'{"event_type": "unknown.event", "payload": {}}',
    ],
)
async def test_invalid_message_goes_to_the_dlq_and_does_not_block_the_next(
    orders: Orders, rabbit: Rabbit, broker: BrokerConnection, caplog: pytest.LogCaptureFixture, broken: bytes
) -> None:
    queue, event = rabbit.name("billing"), rabbit.event()
    body = broken.replace(b"%(type)s", rabbit.event_type.encode())
    subscription = orders.subscription(queue, rabbit.event_type, "billing")
    await EventConsumer(subscription, broker, orders.unit_of_work).declare(rabbit.channel)
    await rabbit.send(queue, body)
    await orders.place(event)
    async with running(orders, broker, subscription):
        await wait_for_effects(orders, "billing", event)
    [dead] = await rabbit.get_all(f"{queue}.dlq")
    assert dead.body == body
    assert dead.headers["x-dead-letter-reason"] in {"invalid_format", "unknown_event_type"}
    assert dead.headers["x-retry-count"] == 0
    assert "robin@example.com" not in caplog.text


async def test_failed_message_is_retried_three_times_without_blocking_others(
    orders: Orders, rabbit: Rabbit, broker: BrokerConnection
) -> None:
    queue, broken, good = rabbit.name("billing"), rabbit.event(), rabbit.event()
    calls: list[tuple[float, UUID]] = []

    async def handle(event: EventEnvelope[OrderPlaced], uow: SqlAlchemyUnitOfWork) -> None:
        calls.append((asyncio.get_running_loop().time(), event.event_id))
        await orders.record(event, uow, "billing")
        if event.event_id == broken.event_id:
            raise ConnectionError("temporary")

    handler = EventHandler[OrderPlaced](rabbit.event_type, EventEnvelope[OrderPlaced], handle)
    async with running(orders, broker, Subscription(queue, (handler,), SHORT_DELAYS)):
        await orders.place(broken, good)

        async def is_dead() -> bool:
            return await rabbit.count(f"{queue}.dlq") == 1

        await wait_until(is_dead)

    assert [event_id for _, event_id in calls] == [broken.event_id, good.event_id] + [broken.event_id] * 3
    times = [time for time, event_id in calls if event_id == broken.event_id]
    pauses = [later - earlier for earlier, later in zip(times, times[1:], strict=False)]
    assert all(pause >= delay.total_seconds() for pause, delay in zip(pauses, SHORT_DELAYS, strict=True))
    [dead] = await rabbit.get_all(f"{queue}.dlq")
    assert json.loads(dead.body)["event_id"] == str(broken.event_id)
    assert dead.headers["x-dead-letter-reason"] == "ConnectionError"
    assert dead.headers["x-retry-count"] == 3
    # The failed attempts left neither a business change nor an inbox record.
    assert await orders.effects("billing") == [good.payload.order_id]
    assert await orders.query("SELECT event_id FROM inbox_messages") == [(good.event_id,)]


async def test_message_succeeds_on_a_retry(orders: Orders, rabbit: Rabbit, broker: BrokerConnection) -> None:
    queue, event, calls = rabbit.name("billing"), rabbit.event(), 0

    async def handle(event: EventEnvelope[OrderPlaced], uow: SqlAlchemyUnitOfWork) -> None:
        nonlocal calls
        calls += 1
        await orders.record(event, uow, "billing")
        if calls < 3:
            raise ConnectionError("temporary")

    handler = EventHandler[OrderPlaced](rabbit.event_type, EventEnvelope[OrderPlaced], handle)
    async with running(orders, broker, Subscription(queue, (handler,), SHORT_DELAYS)):
        await orders.place(event)
        await wait_for_effects(orders, "billing", event)
    assert calls == 3
    assert await rabbit.count(f"{queue}.dlq") == 0


async def test_handler_can_reject_a_message_for_good(orders: Orders, rabbit: Rabbit, broker: BrokerConnection) -> None:
    queue = rabbit.name("billing")

    async def handle(event: EventEnvelope[OrderPlaced], uow: SqlAlchemyUnitOfWork) -> None:
        await orders.record(event, uow, "billing")
        raise RejectedMessageError("order_is_closed")

    handler = EventHandler[OrderPlaced](rabbit.event_type, EventEnvelope[OrderPlaced], handle)
    async with running(orders, broker, Subscription(queue, (handler,), SHORT_DELAYS)):
        await orders.place(rabbit.event())

        async def is_dead() -> bool:
            return await rabbit.count(f"{queue}.dlq") == 1

        await wait_until(is_dead)
    [dead] = await rabbit.get_all(f"{queue}.dlq")
    assert dead.headers["x-dead-letter-reason"] == "order_is_closed"
    assert await orders.effects("billing") == []


async def test_dead_letters_expire_in_the_queues_of_an_older_version(
    orders: Orders, rabbit: Rabbit, broker: BrokerConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The older version declared the queues without a lifetime, and the broker refuses to change their arguments.

    Its dead letters have no lifetime as well. RabbitMQ deletes expired messages only at the head of a queue, so one of
    them would keep all the later ones.
    """
    queue = rabbit.name("billing")
    for name in (queue, f"{queue}.dlq"):
        await rabbit.channel.declare_queue(name, durable=True)
    old = aio_pika.Message(b"old", headers={"x-dead-letter-reason": "invalid_format"}, message_id="old")
    for _ in range(2):
        await rabbit.channel.default_exchange.publish(old, routing_key=f"{queue}.dlq")

    async def count_dead(expected: int) -> bool:
        return await rabbit.count(f"{queue}.dlq") == expected

    async with running(orders, broker, orders.subscription(queue, rabbit.event_type, "billing")):
        await rabbit.send(queue, b"broken")
        await wait_until(lambda: count_dead(3))
    # A second start changes nothing.
    async with running(orders, broker, orders.subscription(queue, rabbit.event_type, "billing")):
        dead = await rabbit.get_all(f"{queue}.dlq")
        assert [(item.body, item.expiration) for item in dead] == [
            (body, MESSAGE_LIFETIME.total_seconds()) for body in (b"old", b"old", b"broken")
        ]
        assert (dead[0].message_id, dead[0].headers) == ("old", {"x-dead-letter-reason": "invalid_format"})

    await rabbit.channel.default_exchange.publish(old, routing_key=f"{queue}.dlq")
    monkeypatch.setattr("contracts.messaging.delayed_retry.MESSAGE_LIFETIME", timedelta(seconds=2))
    async with running(orders, broker, orders.subscription(queue, rabbit.event_type, "billing")):
        await rabbit.send(queue, b"broken")
        await wait_until(lambda: count_dead(2))
        await wait_until(lambda: count_dead(0))
        await orders.place(event := rabbit.event())
        await wait_for_effects(orders, "billing", event)


async def test_parallel_copies_of_an_event_have_one_effect(
    orders: Orders, rabbit: Rabbit, broker: BrokerConnection
) -> None:
    queue, event = rabbit.name("billing"), rabbit.event()
    subscription = orders.subscription(queue, rabbit.event_type, "billing")
    await EventConsumer(subscription, broker, orders.unit_of_work).declare(rabbit.channel)
    for _ in range(20):
        await rabbit.send(queue, event.model_dump_json().encode())
    last = rabbit.event()
    async with running(orders, broker, subscription, subscription, subscription):

        async def is_empty() -> bool:
            return await rabbit.count(queue) == 0

        await wait_until(is_empty)
        await orders.place(last)
        await wait_for_effects(orders, "billing", event, last)


async def test_consumer_continues_after_the_broker_returns(settings: Settings, orders: Orders, rabbit: Rabbit) -> None:
    before, after = rabbit.event(), rabbit.event()
    async with TcpProxy(settings.rabbitmq.host, settings.rabbitmq.port) as proxy:
        proxied = settings.rabbitmq.model_copy(update={"host": "127.0.0.1", "port": proxy.port})
        broker = BrokerConnection(proxied)
        async with running(orders, broker, orders.subscription(rabbit.name("billing"), rabbit.event_type, "billing")):
            await orders.place(before)
            await wait_for_effects(orders, "billing", before)
            await proxy.stop()
            await orders.place(after)
            await asyncio.sleep(0.5)
            await proxy.start()
            await wait_for_effects(orders, "billing", before, after)
        await broker.close()


async def test_event_waits_for_a_consumer_that_has_not_started(
    orders: Orders, rabbit: Rabbit, broker: BrokerConnection
) -> None:
    event = rabbit.event()
    subscription = orders.subscription(rabbit.name("billing"), rabbit.event_type, "billing")
    consumer = EventConsumer(subscription, broker, orders.unit_of_work)
    await orders.place(event)
    await OutboxDispatcher(orders.session_factory, broker, [consumer]).dispatch()
    assert len(await rabbit.get_all(rabbit.name("billing"))) == 1


async def test_application_runs_the_dispatcher_and_the_consumers(
    settings: Settings, orders: Orders, rabbit: Rabbit
) -> None:
    event = rabbit.event()
    subscription = replace(
        orders.subscription(rabbit.name("billing"), rabbit.event_type, "billing"), retry_delays=SHORT_DELAYS
    )
    app = create_app(settings, [subscription])
    async with app.router.lifespan_context(app):
        await orders.place(event)
        await wait_for_effects(orders, "billing", event)
