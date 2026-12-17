import json
from collections.abc import AsyncIterator

import aio_pika
import pytest
import pytest_asyncio
from src.domain.value_objects.outbox_message import OutboxMessage
from src.infrastructure.rabbitmq.event_publisher import EventPublisher

MESSAGE = OutboxMessage(id=7, event_type="interview.started", body={"event_type": "interview.started"})


class Connected:
    def __init__(self) -> None:
        self.value = True

    def is_set(self) -> bool:
        return self.value


class Broker:
    def __init__(self) -> None:
        self.connections: list[Connection] = []
        self.published: list[tuple] = []

    async def connect(self, url: str, timeout: float) -> "Connection":
        self.connections.append(Connection(self))
        return self.connections[-1]


class Connection:
    is_closed = False

    def __init__(self, broker: Broker) -> None:
        self.connected = Connected()
        self._broker = broker

    async def channel(self, on_return_raises: bool) -> "Channel":
        assert on_return_raises
        return Channel(self._broker)

    async def close(self) -> None:
        self.is_closed = True


class Channel:
    is_closed = False

    def __init__(self, broker: Broker) -> None:
        self._broker = broker

    async def declare_exchange(self, name: str, kind: aio_pika.ExchangeType, durable: bool) -> "Channel":
        assert (name, kind, durable) == ("platform.events", aio_pika.ExchangeType.TOPIC, True)
        return self

    async def publish(self, message: aio_pika.Message, routing_key: str, mandatory: bool, timeout: float) -> None:
        self._broker.published.append((message, routing_key, mandatory))


@pytest.fixture
def broker(monkeypatch: pytest.MonkeyPatch) -> Broker:
    broker = Broker()
    monkeypatch.setattr(aio_pika, "connect", broker.connect)
    return broker


@pytest_asyncio.fixture
async def publisher(broker: Broker) -> AsyncIterator[EventPublisher]:
    publisher = EventPublisher("amqp://x")
    yield publisher
    await publisher.close()


async def test_event_is_persistent_and_must_reach_a_queue(broker: Broker, publisher: EventPublisher) -> None:
    await publisher.open()
    await publisher.publish(MESSAGE)
    await publisher.publish(MESSAGE)

    message, routing_key, mandatory = broker.published[0]
    assert (routing_key, mandatory) == ("interview.started", True)
    assert json.loads(message.body) == MESSAGE.body
    assert (message.message_id, message.delivery_mode) == ("7", aio_pika.DeliveryMode.PERSISTENT)
    assert len(broker.connections) == 1


async def test_dropped_connection_is_opened_again(broker: Broker, publisher: EventPublisher) -> None:
    await publisher.open()
    broker.connections[0].connected.value = False

    await publisher.publish(MESSAGE)

    assert len(broker.connections) == 2 and broker.connections[0].is_closed
