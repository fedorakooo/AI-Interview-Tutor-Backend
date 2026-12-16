import asyncio

from aio_pika import DeliveryMode, ExchangeType, Message
from aio_pika.abc import AbstractChannel, AbstractConnection, AbstractExchange
from pydantic import BaseModel
from shared_models.messaging import EventEnvelope

from src.adapters.broker import connect
from src.application.interfaces import IResultPublisher
from src.config import RabbitMQSettings

EVENTS_EXCHANGE = "platform.events"


class EventPublisher(IResultPublisher):
    """Publishes to the common exchange of events. The connection opens on the first use and after a failure."""

    def __init__(self, settings: RabbitMQSettings, confirm_timeout_seconds: float = 10.0) -> None:
        self._settings = settings
        self._confirm_timeout_seconds = confirm_timeout_seconds
        self._lock = asyncio.Lock()
        self._connection: AbstractConnection | None = None
        self._channel: AbstractChannel | None = None
        self._exchange: AbstractExchange | None = None

    async def publish[PayloadT: BaseModel](self, event: EventEnvelope[PayloadT]) -> None:
        exchange = await self._open()
        await exchange.publish(
            Message(
                body=event.model_dump_json().encode(),
                content_type="application/json",
                type=event.event_type,
                message_id=str(event.event_id),
                delivery_mode=DeliveryMode.PERSISTENT,
            ),
            routing_key=event.event_type,
            # The worker stores no results, so an event that no queue receives is an error and the job is repeated.
            mandatory=True,
            timeout=self._confirm_timeout_seconds,
        )

    async def close(self) -> None:
        connection, self._connection = self._connection, None
        if connection is not None:
            await connection.close()

    async def _open(self) -> AbstractExchange:
        async with self._lock:
            is_open = (
                self._connection is not None
                and not self._connection.is_closed
                and self._connection.connected.is_set()
                and self._channel is not None
                and not self._channel.is_closed
            )
            if not is_open or self._exchange is None:
                await self.close()
                self._connection = await connect(self._settings)
                self._channel = await self._connection.channel(on_return_raises=True)
                self._exchange = await self._channel.declare_exchange(EVENTS_EXCHANGE, ExchangeType.TOPIC, durable=True)
            return self._exchange
