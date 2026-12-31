import asyncio
from collections.abc import Awaitable, Callable

from aio_pika import DeliveryMode, ExchangeType, Message
from aio_pika.abc import AbstractChannel, AbstractConnection, AbstractExchange
from pydantic import BaseModel

from contracts.messaging.envelope import EventEnvelope

EVENTS_EXCHANGE = "platform.events"


class WorkerEventPublisher:
    """Publishes to the common exchange of events. The connection opens on the first use and after a failure."""

    def __init__(
        self, connect: Callable[[], Awaitable[AbstractConnection]], confirm_timeout_seconds: float = 10.0
    ) -> None:
        self._connect = connect
        self._confirm_timeout_seconds = confirm_timeout_seconds
        self._lock = asyncio.Lock()
        self._connection: AbstractConnection | None = None
        self._channel: AbstractChannel | None = None
        self._exchange: AbstractExchange | None = None

    async def publish[PayloadT: BaseModel](self, event: EventEnvelope[PayloadT]) -> None:
        exchange = await self._open()
        confirmation = await exchange.publish(
            Message(
                body=event.model_dump_json().encode(),
                content_type="application/json",
                type=event.event_type,
                message_id=str(event.event_id),
                delivery_mode=DeliveryMode.PERSISTENT,
            ),
            routing_key=event.event_type,
            # The worker stores no results, so an event that no queue receives is an error and the task is repeated.
            mandatory=True,
            timeout=self._confirm_timeout_seconds,
        )
        if confirmation is None:
            raise ConnectionError("Event delivery requires publisher confirms")

    async def close(self) -> None:
        async with self._lock:
            await self._disconnect()

    async def _disconnect(self) -> None:
        connection, self._connection = self._connection, None
        self._channel = None
        self._exchange = None
        if connection is not None:
            await connection.close()

    async def _open(self) -> AbstractExchange:
        async with self._lock:
            if (
                self._connection is not None
                and not self._connection.is_closed
                and self._connection.connected.is_set()
                and self._channel is not None
                and not self._channel.is_closed
                and self._exchange is not None
            ):
                return self._exchange

            await self._disconnect()
            connection = await self._connect()
            try:
                async with asyncio.timeout(self._confirm_timeout_seconds):
                    channel = await connection.channel(publisher_confirms=True, on_return_raises=True)
                    exchange = await channel.declare_exchange(EVENTS_EXCHANGE, ExchangeType.TOPIC, durable=True)
            except BaseException:
                await connection.close()
                raise
            self._connection, self._channel, self._exchange = connection, channel, exchange
            return exchange
