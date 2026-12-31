import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest
from contracts.messaging import EventEnvelope
from src.adapters import event_publisher
from src.config import RabbitMQSettings


def connection() -> MagicMock:
    broker = MagicMock(is_closed=False, channel=AsyncMock(), close=AsyncMock())
    broker.channel.return_value.is_closed = False
    return broker


async def test_failed_setup_never_reuses_previous_exchange(monkeypatch: pytest.MonkeyPatch) -> None:
    first, failed, recovered = connection(), connection(), connection()
    failed.channel.return_value.declare_exchange.side_effect = TimeoutError
    monkeypatch.setattr(event_publisher, "connect", AsyncMock(side_effect=[first, failed, recovered]))
    publisher = event_publisher.EventPublisher(RabbitMQSettings())
    event = EventEnvelope(event_type="test.done", payload={})
    await publisher.publish(event)
    first.is_closed = True
    with pytest.raises(TimeoutError):
        await publisher.publish(event)
    await publisher.publish(event)
    first.channel.return_value.declare_exchange.return_value.publish.assert_awaited_once()
    failed.close.assert_awaited_once()
    recovered.channel.return_value.declare_exchange.return_value.publish.assert_awaited_once()
    await publisher.close()


async def test_cancelled_declaration_closes_partial_connection(monkeypatch: pytest.MonkeyPatch) -> None:
    broker = connection()
    broker.channel.side_effect = asyncio.CancelledError
    monkeypatch.setattr(event_publisher, "connect", AsyncMock(return_value=broker))
    publisher = event_publisher.EventPublisher(RabbitMQSettings())
    with pytest.raises(asyncio.CancelledError):
        await publisher.publish(EventEnvelope(event_type="test.done", payload={}))
    broker.close.assert_awaited_once()


async def test_unconfirmed_event_fails_without_local_republish(monkeypatch: pytest.MonkeyPatch) -> None:
    broker = connection()
    publish = broker.channel.return_value.declare_exchange.return_value.publish
    publish.return_value = None
    monkeypatch.setattr(event_publisher, "connect", AsyncMock(return_value=broker))
    publisher = event_publisher.EventPublisher(RabbitMQSettings())
    event = EventEnvelope(event_type="test.done", payload={})
    with pytest.raises(ConnectionError):
        await publisher.publish(event)
    broker.channel.assert_awaited_once_with(publisher_confirms=True, on_return_raises=True)
    publish.assert_awaited_once()
    assert publish.await_args.kwargs == {"routing_key": "test.done", "mandatory": True, "timeout": 10}
    assert publish.await_args.args[0].message_id == str(event.event_id)
    await publisher.close()
