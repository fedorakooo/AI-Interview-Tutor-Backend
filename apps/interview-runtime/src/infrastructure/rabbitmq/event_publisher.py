import asyncio
import contextlib
import json

import aio_pika
from aio_pika import DeliveryMode, ExchangeType, Message
from aio_pika.abc import AbstractChannel, AbstractConnection, AbstractExchange

from src.domain.interfaces.messaging.event_publisher import IEventPublisher
from src.domain.value_objects.outbox_message import OutboxMessage
from src.infrastructure.mappers.outbox_message_row_mapper import EVENTS_EXCHANGE

CONNECT_TIMEOUT_SECONDS = 5.0
CONFIRM_TIMEOUT_SECONDS = 10.0


class EventPublisher(IEventPublisher):
    def __init__(self, amqp_url: str) -> None:
        self._amqp_url = amqp_url
        self._connection: AbstractConnection | None = None
        self._channel: AbstractChannel | None = None
        self._exchange: AbstractExchange | None = None
        self._lock = asyncio.Lock()

    async def open(self) -> None:
        await self._get_exchange()

    async def publish(self, message: OutboxMessage) -> None:
        exchange = await self._get_exchange()
        await exchange.publish(
            Message(
                body=json.dumps(message.body, ensure_ascii=False, separators=(",", ":")).encode(),
                content_type="application/json",
                type=message.event_type,
                # aio-pika matches returned messages by this id, so it must be unique within the channel.
                message_id=str(message.id),
                delivery_mode=DeliveryMode.PERSISTENT,
            ),
            routing_key=message.event_type,
            # A topic exchange drops an event without a queue. The queue of Core can be missing before its first start.
            mandatory=True,
            timeout=CONFIRM_TIMEOUT_SECONDS,
        )

    async def close(self) -> None:
        async with self._lock:
            await self._close()

    async def _get_exchange(self) -> AbstractExchange:
        async with self._lock:
            connection = self._connection
            # A connection that the broker dropped is not "closed" for aio-pika, so "connected" is checked as well.
            if connection is not None and not connection.is_closed and connection.connected.is_set():
                if self._exchange is not None and self._channel is not None and not self._channel.is_closed:
                    return self._exchange
            else:
                await self._close()
                connection = await aio_pika.connect(self._amqp_url, timeout=CONNECT_TIMEOUT_SECONDS)
                self._connection = connection
            self._channel = await connection.channel(on_return_raises=True)
            self._exchange = await self._channel.declare_exchange(EVENTS_EXCHANGE, ExchangeType.TOPIC, durable=True)
            return self._exchange

    async def _close(self) -> None:
        connection, self._connection = self._connection, None
        self._channel, self._exchange = None, None
        if connection is not None:
            with contextlib.suppress(Exception):
                await connection.close()
