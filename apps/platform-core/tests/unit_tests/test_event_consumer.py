import asyncio
from unittest.mock import AsyncMock, MagicMock

from platform_core.platform.messaging.consumer import EventConsumer, EventHandler, Subscription


async def test_dispatcher_and_consumer_never_declare_a_queue_at_the_same_time() -> None:
    """RabbitMQ can confirm the second of two parallel bindings before it routes, and then it drops the next event."""
    calls: list[str] = []

    def channel(name: str) -> AsyncMock:
        async def declare_queue(*_: object, **__: object) -> AsyncMock:
            calls.append(name)
            await asyncio.sleep(0)
            return AsyncMock(get=AsyncMock(return_value=None))

        return AsyncMock(declare_queue=declare_queue)

    subscription = Subscription("orders", (EventHandler("order.placed", MagicMock(), AsyncMock()),))
    consumer = EventConsumer(subscription, MagicMock(), MagicMock())
    await asyncio.gather(consumer.declare(channel("dispatcher")), consumer.declare(channel("consumer")))
    assert calls == ["dispatcher"] * 5 + ["consumer"] * 5
