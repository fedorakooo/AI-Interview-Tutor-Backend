import asyncio
import sys
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from unittest.mock import patch
from uuid import UUID, uuid4

import pytest
from aio_pika.abc import AbstractIncomingMessage
from contracts.messaging.delayed_retry import MESSAGE_LIFETIME

from platform_core.config import Settings
from platform_core.platform.background import BackgroundTask
from platform_core.platform.db.engine import create_engine, create_session_factory
from platform_core.platform.messaging.broker import BrokerConnection
from platform_core.platform.messaging.cleanup import OutboxCleanup
from platform_core.platform.messaging.consumer import EventConsumer
from platform_core.platform.messaging.dispatcher import OutboxDispatcher
from platform_core.platform.messaging.models import OutboxMessageORM
from platform_core.platform.messaging.outbox import SqlAlchemyOutbox
from tests.integration_tests.messaging.conftest import OrderPlaced, Orders, Rabbit, wait_until
from tests.integration_tests.messaging.crashing_dispatcher import CRASH_EXIT_CODE
from tests.integration_tests.tcp_proxy import TcpProxy

EventIds = Callable[[list[AbstractIncomingMessage]], list[UUID]]
PENDING = "SELECT attempts, last_error FROM outbox_messages WHERE published_at IS NULL"


async def subscribe(rabbit: Rabbit, orders: Orders, broker: BrokerConnection, name: str) -> EventConsumer:
    """Create the queue of a consumer without starting it."""
    consumer = EventConsumer(
        orders.subscription(rabbit.name(name), rabbit.event_type, name), broker, orders.unit_of_work
    )
    await consumer.declare(rabbit.channel)
    return consumer


async def test_rolled_back_operation_sends_nothing(orders: Orders, rabbit: Rabbit) -> None:
    with pytest.raises(ValueError, match="rule"):
        async with orders.unit_of_work() as uow:
            await SqlAlchemyOutbox(uow.session).add_event(rabbit.event())
            raise ValueError("rule")
    assert await orders.query(PENDING) == []


async def test_same_message_is_stored_once_per_destination(orders: Orders, rabbit: Rabbit) -> None:
    event, task, task_id = rabbit.event(), OrderPlaced(order_id=uuid4()), uuid4()
    async with orders.unit_of_work() as uow:
        outbox = SqlAlchemyOutbox(uow.session)
        for _ in range(2):
            await outbox.add_event(event)
            await outbox.add_task("first", task, task_id)
            await outbox.add_task("second", task, task_id)
    rows = await orders.query("SELECT exchange, routing_key FROM outbox_messages ORDER BY id")
    assert rows == [("platform.events", rabbit.event_type), ("", "first"), ("", "second")]


async def test_operation_succeeds_while_the_broker_is_down_and_the_message_leaves_later(
    settings: Settings, orders: Orders, rabbit: Rabbit, broker: BrokerConnection, event_ids: EventIds
) -> None:
    await subscribe(rabbit, orders, broker, "billing")
    queue = rabbit.name("billing")
    async with TcpProxy(settings.rabbitmq.host, settings.rabbitmq.port) as proxy:
        proxied = settings.rabbitmq.model_copy(update={"host": "127.0.0.1", "port": proxy.port})
        core_broker = BrokerConnection(proxied)
        task = BackgroundTask("dispatcher", OutboxDispatcher(orders.session_factory, core_broker).dispatch, 0.05)
        task.start()
        try:
            before = rabbit.event()
            await orders.place(before)
            await wait_until(lambda: has_count(rabbit, queue, 1))

            await proxy.stop()
            during = rabbit.event()
            await orders.place(during)
            await asyncio.sleep(1)
            assert await orders.effects("order") == [before.payload.order_id, during.payload.order_id]
            assert len(await orders.query(PENDING)) == 1

            await proxy.start()
            await wait_until(lambda: has_count(rabbit, queue, 2))
            assert event_ids(await rabbit.get_all(queue)) == [before.event_id, during.event_id]
            await wait_until(lambda: nothing_is_pending(orders))
        finally:
            await task.stop()
            await core_broker.close()


async def test_crash_after_publishing_repeats_the_message_but_not_the_effect(
    orders: Orders, rabbit: Rabbit, broker: BrokerConnection
) -> None:
    consumer = await subscribe(rabbit, orders, broker, "billing")
    queue, event = rabbit.name("billing"), rabbit.event()
    await orders.place(event)

    process = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "tests.integration_tests.messaging.crashing_dispatcher"
    )
    assert await process.wait() == CRASH_EXIT_CODE
    await wait_until(lambda: has_count(rabbit, queue, 1))
    assert len(await orders.query(PENDING)) == 1

    await OutboxDispatcher(orders.session_factory, broker).dispatch()
    await wait_until(lambda: has_count(rabbit, queue, 2))
    assert await orders.query(PENDING) == []

    other = rabbit.event()
    await orders.place(other)
    await OutboxDispatcher(orders.session_factory, broker).dispatch()
    task = BackgroundTask("consumer", consumer.consume, 0.05)
    task.start()
    try:
        # The later event shows that both copies of the first one have been processed.
        await wait_until(lambda: has_effects(orders, "billing", [event.payload.order_id, other.payload.order_id]))
    finally:
        await task.stop()
    assert await orders.query("SELECT event_id FROM inbox_messages ORDER BY processed_at") == [
        (event.event_id,),
        (other.event_id,),
    ]


async def test_two_dispatchers_publish_a_thousand_messages_without_loss(
    settings: Settings, orders: Orders, rabbit: Rabbit, broker: BrokerConnection, event_ids: EventIds
) -> None:
    await subscribe(rabbit, orders, broker, "billing")
    events = [rabbit.event() for _ in range(1000)]
    await orders.place(*events)

    async def run_dispatcher() -> int:
        engine, own_broker = create_engine(settings.postgres), BrokerConnection(settings.rabbitmq)
        dispatcher = OutboxDispatcher(create_session_factory(engine), own_broker, batch_size=50)
        batches = 0
        try:
            while not await nothing_is_pending(orders):
                await dispatcher.dispatch()
                batches += 1
        finally:
            await own_broker.close()
            await engine.dispose()
        return batches

    batches = await asyncio.gather(run_dispatcher(), run_dispatcher())
    received = event_ids(await rabbit.get_all(rabbit.name("billing")))
    assert len(received) == 1000
    assert set(received) == {event.event_id for event in events}
    assert min(batches) > 1, "Both dispatchers took part"


async def test_parallel_dispatchers_never_take_the_same_rows(
    orders: Orders, rabbit: Rabbit, broker: BrokerConnection, event_ids: EventIds
) -> None:
    await subscribe(rabbit, orders, broker, "billing")
    first, second = rabbit.event(), rabbit.event()
    await orders.place(first, second)
    async with orders.unit_of_work() as other_dispatcher:
        await other_dispatcher.session.execute(OutboxDispatcher.pending_messages(limit=1))
        await OutboxDispatcher(orders.session_factory, broker).dispatch()
    assert event_ids(await rabbit.get_all(rabbit.name("billing"))) == [second.event_id]


async def test_task_without_a_queue_waits_for_it(orders: Orders, rabbit: Rabbit, broker: BrokerConnection) -> None:
    queue, task = rabbit.name("worker"), OrderPlaced(order_id=uuid4())
    async with orders.unit_of_work() as uow:
        await SqlAlchemyOutbox(uow.session).add_task(queue, task, uuid4())
    dispatcher = OutboxDispatcher(orders.session_factory, broker)

    await dispatcher.dispatch()
    assert await orders.query(PENDING) == [(1, "PublishError")]
    await dispatcher.dispatch()
    assert await orders.query(PENDING) == [(1, "PublishError")], "The next attempt is delayed"

    await rabbit.channel.declare_queue(queue, durable=True)
    await orders.query("UPDATE outbox_messages SET next_attempt_at = now()")
    await dispatcher.dispatch()
    [message] = await rabbit.get_all(queue)
    assert OrderPlaced.model_validate_json(message.body) == task
    assert await orders.query(PENDING) == []


async def test_a_task_expires_in_the_queue_and_an_event_waits_for_its_consumer(
    orders: Orders, rabbit: Rabbit, broker: BrokerConnection
) -> None:
    await subscribe(rabbit, orders, broker, "billing")
    # As an older version left it, without a lifetime of its own.
    await rabbit.channel.declare_queue(queue := rabbit.name("worker"), durable=True)
    async with orders.unit_of_work() as uow:
        await SqlAlchemyOutbox(uow.session).add_task(queue, OrderPlaced(order_id=uuid4()), uuid4())
        await SqlAlchemyOutbox(uow.session).add_event(rabbit.event())
    await OutboxDispatcher(orders.session_factory, broker).dispatch()
    [task], [event] = await rabbit.get_all(queue), await rabbit.get_all(rabbit.name("billing"))
    assert (task.expiration, event.expiration) == (MESSAGE_LIFETIME.total_seconds(), None)


async def test_secret_that_expires_after_selection_is_discarded_before_publication(
    orders: Orders, rabbit: Rabbit, broker: BrokerConnection
) -> None:
    await rabbit.channel.declare_queue(queue := rabbit.name("expired"))
    deadline = datetime.now(UTC) + timedelta(minutes=30)
    async with orders.unit_of_work() as uow:
        await SqlAlchemyOutbox(uow.session).add_task(
            queue, OrderPlaced(order_id=uuid4()), uuid4(), secret_expires_at=deadline
        )
    dispatcher = OutboxDispatcher(orders.session_factory, broker)
    selected = dispatcher.pending_messages(100)
    with (
        patch.object(dispatcher, "pending_messages", return_value=selected),
        patch("platform_core.platform.messaging.dispatcher.datetime") as clock,
    ):
        clock.now.return_value = deadline
        await dispatcher.dispatch()
    assert await rabbit.get_all(queue) == []
    assert await orders.query("SELECT id FROM outbox_messages") == []


async def test_only_sensitive_bodies_are_erased_after_the_publication(
    orders: Orders, rabbit: Rabbit, broker: BrokerConnection
) -> None:
    await rabbit.channel.declare_queue(queue := rabbit.name("sensitive"))
    task = OrderPlaced(order_id=uuid4())
    async with orders.unit_of_work() as uow:
        for expires_at in (datetime.now(UTC) + timedelta(hours=1), None):
            await SqlAlchemyOutbox(uow.session).add_task(queue, task, uuid4(), secret_expires_at=expires_at)
    body = task.model_dump(mode="json")
    bodies = "SELECT body FROM outbox_messages ORDER BY id"
    assert await orders.query(bodies) == [(body,), (body,)]
    await OutboxDispatcher(orders.session_factory, broker).dispatch()
    assert await orders.query(bodies) == [({},), (body,)]


async def test_undeliverable_secret_is_deleted_when_it_expires(
    orders: Orders, rabbit: Rabbit, broker: BrokerConnection, caplog: pytest.LogCaptureFixture
) -> None:
    now, queue, task = datetime.now(UTC), rabbit.name("missing"), OrderPlaced(order_id=uuid4())
    async with orders.unit_of_work() as uow:
        for expires_at in (now + timedelta(hours=1), now + timedelta(hours=2), None):
            await SqlAlchemyOutbox(uow.session).add_task(queue, task, uuid4(), secret_expires_at=expires_at)
    dispatcher, cleanup = (
        OutboxDispatcher(orders.session_factory, broker),
        OutboxCleanup(orders.session_factory, batch_size=1),
    )
    await dispatcher.dispatch()
    assert await cleanup.delete_expired_secrets() is False
    assert await orders.query(PENDING) == [(1, "PublishError")] * 3

    await orders.query("UPDATE outbox_messages SET next_attempt_at = now()")
    await orders.query(
        "UPDATE outbox_messages SET secret_expires_at = now() WHERE id = (SELECT min(id) FROM outbox_messages)"
    )
    # The queue appears too late: a dead link is not sent.
    await rabbit.channel.declare_queue(queue, durable=True)
    await dispatcher.dispatch()
    assert len(await rabbit.get_all(queue)) == 2
    while await cleanup.delete_expired_secrets():
        pass
    assert await orders.query(PENDING) == []
    assert "Outbox message expired" in caplog.text
    assert str(task.order_id) not in caplog.text


async def test_failed_message_does_not_stop_the_others(
    orders: Orders, rabbit: Rabbit, broker: BrokerConnection, event_ids: EventIds
) -> None:
    await subscribe(rabbit, orders, broker, "billing")
    event = rabbit.event()
    async with orders.unit_of_work() as uow:
        await SqlAlchemyOutbox(uow.session).add_task("test.missing", OrderPlaced(order_id=uuid4()), uuid4())
        await SqlAlchemyOutbox(uow.session).add_event(event)
    await OutboxDispatcher(orders.session_factory, broker).dispatch()
    assert event_ids(await rabbit.get_all(rabbit.name("billing"))) == [event.event_id]


async def test_cleanup_deletes_only_messages_published_more_than_14_days_ago(orders: Orders, rabbit: Rabbit) -> None:
    now = datetime.now(UTC)
    async with orders.unit_of_work() as uow:
        for name, days, is_published in [
            ("old", 15, True),
            ("older", 16, True),
            ("new", 13, True),
            ("stuck", 20, False),
        ]:
            created_at = now - timedelta(days=days)
            uow.session.add(
                OutboxMessageORM(
                    message_id=uuid4(),
                    message_type=name,
                    exchange="",
                    routing_key="queue",
                    body={},
                    created_at=created_at,
                    published_at=created_at if is_published else None,
                )
            )
    cleanup = OutboxCleanup(orders.session_factory, batch_size=1)
    while await cleanup.delete_old():
        pass
    rows = await orders.query("SELECT message_type FROM outbox_messages ORDER BY id")
    assert rows == [("new",), ("stuck",)]


async def has_count(rabbit: Rabbit, queue: str, count: int) -> bool:
    return await rabbit.count(queue) == count


async def has_effects(orders: Orders, effect: str, order_ids: list[UUID]) -> bool:
    return await orders.effects(effect) == order_ids


async def nothing_is_pending(orders: Orders) -> bool:
    return await orders.query(PENDING) == []
