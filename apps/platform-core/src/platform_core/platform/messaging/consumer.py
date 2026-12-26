import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from aio_pika import ExchangeType
from aio_pika.abc import AbstractChannel, AbstractQueue
from contracts.messaging.delayed_retry import DEFAULT_RETRY_DELAYS, DelayedRetryPolicy, RejectedMessageError
from contracts.messaging.envelope import EventEnvelope
from pydantic import ValidationError

from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.platform.messaging.broker import BrokerConnection
from platform_core.platform.messaging.inbox import Inbox
from platform_core.platform.messaging.outbox import EVENTS_EXCHANGE

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class EventHandler[PayloadT]:
    """Handles one event type. ``handle`` changes data only through the unit of work that it receives."""

    event_type: str
    envelope: type[EventEnvelope[PayloadT]]
    handle: Callable[[EventEnvelope[PayloadT], SqlAlchemyUnitOfWork], Awaitable[None]]


@dataclass(frozen=True)
class Subscription:
    """One consumer of events. It has its own queue, so other consumers get the same events."""

    queue: str
    handlers: tuple[EventHandler[Any], ...]
    retry_delays: Sequence[timedelta] = DEFAULT_RETRY_DELAYS
    message_ttl: timedelta | None = None


class EventConsumer:
    """Runs every handler in one transaction with the inbox record, so a repeated event has one effect."""

    def __init__(
        self, subscription: Subscription, broker: BrokerConnection, unit_of_work: Callable[[], SqlAlchemyUnitOfWork]
    ) -> None:
        self.queue_name = subscription.queue
        self._handlers = {handler.event_type: handler for handler in subscription.handlers}
        self._broker = broker
        self._unit_of_work = unit_of_work
        self._retry_policy = DelayedRetryPolicy(
            subscription.queue, delays=subscription.retry_delays, message_ttl=subscription.message_ttl
        )
        self._declaration = asyncio.Lock()

    async def declare(self, channel: AbstractChannel) -> AbstractQueue:
        """Create the queues and subscribe the main one to its event types."""
        # The dispatcher and the consumer both come here. RabbitMQ can confirm the second of two parallel bindings
        # before it routes, and then it drops the first event.
        async with self._declaration:
            exchange = await channel.declare_exchange(EVENTS_EXCHANGE, ExchangeType.TOPIC, durable=True)
            queue = await self._retry_policy.declare(channel)
            for event_type in self._handlers:
                await queue.bind(exchange, routing_key=event_type)
            return queue

    async def consume(self) -> bool:
        """Process messages one by one until the connection is lost."""
        connection = await self._broker.get()
        channel = await connection.channel(on_return_raises=True)
        try:
            await channel.set_qos(prefetch_count=10)
            queue = await self.declare(channel)
            logger.info("Consumer started queue=%s", self.queue_name)
            async with queue.iterator() as messages:
                async for message in messages:
                    await self._retry_policy.process(channel, message, self._handle)
        finally:
            with contextlib.suppress(Exception):
                await channel.close()
        logger.warning("Consumer lost its connection queue=%s", self.queue_name)
        return False

    async def _handle(self, body: bytes) -> None:
        handler, event = self._parse(body)
        async with self._unit_of_work() as uow:
            if not await Inbox(uow.session).register(self.queue_name, event.event_id, event.event_type):
                logger.info("Skipped a repeated event queue=%s event_id=%s", self.queue_name, event.event_id)
                return
            await handler.handle(event, uow)

    def _parse(self, body: bytes) -> tuple[EventHandler[Any], EventEnvelope[Any]]:
        try:
            event_type = EventEnvelope[Any].model_validate_json(body).event_type
            handler = self._handlers.get(event_type)
            if handler is None:
                raise RejectedMessageError("unknown_event_type")
            return handler, handler.envelope.model_validate_json(body)
        except ValidationError:
            # The validation error quotes the message, so it must not reach the log.
            raise RejectedMessageError("invalid_format") from None
