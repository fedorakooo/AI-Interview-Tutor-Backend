import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

import aio_pika
import pytest
import pytest_asyncio
from aio_pika.abc import AbstractChannel, AbstractIncomingMessage
from pydantic import BaseModel
from shared_models.messaging.envelope import EventEnvelope
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from platform_core.config import Settings
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.platform.messaging.broker import BrokerConnection
from platform_core.platform.messaging.consumer import EventHandler, Subscription
from platform_core.platform.messaging.outbox import SqlAlchemyOutbox

SHORT_DELAYS = (timedelta(milliseconds=300), timedelta(milliseconds=400), timedelta(milliseconds=500))


class OrderPlaced(BaseModel):
    order_id: UUID


async def wait_until(condition: Callable[[], Awaitable[bool]], timeout: float = 20.0) -> None:
    async with asyncio.timeout(timeout):
        while not await condition():
            await asyncio.sleep(0.05)


@dataclass
class Rabbit:
    """Direct access to the broker. Names are unique in every test, and the queues are deleted after it."""

    channel: AbstractChannel
    suffix: str = field(default_factory=lambda: uuid4().hex[:8])
    queues: set[str] = field(default_factory=set)

    @property
    def event_type(self) -> str:
        return f"test_{self.suffix}.order_placed"

    def name(self, name: str) -> str:
        queue = f"test.{self.suffix}.{name}"
        delays = (f".retry.{int(delay.total_seconds() * 1000)}ms" for delay in SHORT_DELAYS)
        self.queues |= {queue, f"{queue}.dlq", *(queue + delay for delay in delays)}
        return queue

    async def get_all(self, queue_name: str) -> list[AbstractIncomingMessage]:
        queue = await self.channel.get_queue(queue_name)
        messages = []
        while message := await queue.get(no_ack=True, fail=False):
            messages.append(message)
        return messages

    async def count(self, queue_name: str) -> int:
        queue = await self.channel.declare_queue(queue_name, passive=True)
        return queue.declaration_result.message_count or 0

    async def send(self, queue_name: str, body: bytes) -> None:
        await self.channel.default_exchange.publish(aio_pika.Message(body), routing_key=queue_name)

    def event(self, order_id: UUID | None = None) -> EventEnvelope[OrderPlaced]:
        return EventEnvelope(event_type=self.event_type, payload=OrderPlaced(order_id=order_id or uuid4()))


@pytest_asyncio.fixture
async def rabbit(settings: Settings) -> AsyncIterator[Rabbit]:
    broker = BrokerConnection(settings.rabbitmq)
    rabbit = Rabbit(await (await broker.get()).channel(on_return_raises=True))
    yield rabbit
    for queue in rabbit.queues:
        await rabbit.channel.queue_delete(queue)
    await broker.close()


@pytest_asyncio.fixture
async def broker(settings: Settings) -> AsyncIterator[BrokerConnection]:
    broker = BrokerConnection(settings.rabbitmq)
    yield broker
    await broker.close()


@dataclass
class Orders:
    """A small business module: it writes its own table and uses the platform components."""

    engine: AsyncEngine
    session_factory: async_sessionmaker[AsyncSession]

    def unit_of_work(self) -> SqlAlchemyUnitOfWork:
        return SqlAlchemyUnitOfWork(self.session_factory)

    async def place(self, *events: EventEnvelope[OrderPlaced]) -> None:
        async with self.unit_of_work() as uow:
            for event in events:
                await self.record(event, uow)
                await SqlAlchemyOutbox(uow.session).add_event(event)

    async def record(self, event: EventEnvelope[OrderPlaced], uow: SqlAlchemyUnitOfWork, effect: str = "order") -> None:
        await uow.session.execute(
            text("INSERT INTO test_effects (order_id, effect) VALUES (:order_id, :effect)"),
            {"order_id": event.payload.order_id, "effect": effect},
        )

    def subscription(self, queue: str, event_type: str, effect: str) -> Subscription:
        async def handle(event: EventEnvelope[OrderPlaced], uow: SqlAlchemyUnitOfWork) -> None:
            await self.record(event, uow, effect)

        return Subscription(queue, (EventHandler(event_type, EventEnvelope[OrderPlaced], handle),), SHORT_DELAYS)

    async def effects(self, effect: str) -> list[UUID]:
        rows = await self.query("SELECT order_id FROM test_effects WHERE effect = :effect ORDER BY id", effect=effect)
        return [row[0] for row in rows]

    async def query(self, statement: str, **parameters: Any) -> list[Any]:
        async with self.engine.begin() as connection:
            result = await connection.execute(text(statement), parameters)
            return list(result.all()) if result.returns_rows else []


@pytest_asyncio.fixture
async def orders(engine: AsyncEngine, session_factory: async_sessionmaker[AsyncSession]) -> AsyncIterator[Orders]:
    orders = Orders(engine, session_factory)
    await orders.query("TRUNCATE outbox_messages, inbox_messages")
    await orders.query("DROP TABLE IF EXISTS test_effects")
    await orders.query("CREATE TABLE test_effects (id serial PRIMARY KEY, order_id uuid NOT NULL, effect text)")
    yield orders
    await orders.query("DROP TABLE test_effects")


@pytest.fixture
def event_ids() -> Callable[[list[AbstractIncomingMessage]], list[UUID]]:
    return lambda messages: [UUID(json.loads(message.body)["event_id"]) for message in messages]
