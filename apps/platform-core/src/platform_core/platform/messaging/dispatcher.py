import asyncio
import json
import logging
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from aio_pika import DeliveryMode, ExchangeType, Message
from aio_pika.abc import AbstractChannel, AbstractConnection, AbstractExchange
from contracts.messaging.delayed_retry import MESSAGE_LIFETIME
from sqlalchemy import Select, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from platform_core.platform.messaging.broker import BrokerConnection
from platform_core.platform.messaging.consumer import EventConsumer
from platform_core.platform.messaging.models import OutboxMessageORM
from platform_core.platform.messaging.outbox import EVENTS_EXCHANGE, TASKS_EXCHANGE

logger = logging.getLogger(__name__)

MAX_RETRY_DELAY = timedelta(minutes=5)


class OutboxDispatcher:
    """Publishes stored messages at least once. Several dispatchers can run in parallel.

    The rows stay locked until the broker confirms them. If the process stops before the commit, the lock is released
    and the messages are published again.
    """

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        broker: BrokerConnection,
        consumers: Sequence[EventConsumer] = (),
        batch_size: int = 100,
        confirm_timeout_seconds: float = 10.0,
    ) -> None:
        self._session_factory = session_factory
        self._broker = broker
        self._consumers = consumers
        self._batch_size = batch_size
        self._confirm_timeout_seconds = confirm_timeout_seconds
        self._connection: AbstractConnection | None = None
        self._channel: AbstractChannel | None = None
        self._exchanges: dict[str, AbstractExchange] = {}

    @staticmethod
    def pending_messages(limit: int) -> Select[tuple[OutboxMessageORM]]:
        """Lock the oldest waiting messages and skip those that another dispatcher has locked."""
        now = datetime.now(UTC)
        return (
            select(OutboxMessageORM)
            .where(
                OutboxMessageORM.published_at.is_(None),
                OutboxMessageORM.next_attempt_at <= now,
                or_(OutboxMessageORM.secret_expires_at.is_(None), OutboxMessageORM.secret_expires_at > now),
            )
            .order_by(OutboxMessageORM.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )

    async def dispatch(self) -> bool:
        """Publish one batch and tell whether more messages are probably waiting."""
        # The broker comes first: while it is down, no rows are locked and no attempts are counted.
        await self._open_channel()
        now = datetime.now(UTC)
        async with self._session_factory.begin() as session:
            messages = (await session.scalars(self.pending_messages(self._batch_size))).all()
            results = await asyncio.gather(*(self._publish(message) for message in messages), return_exceptions=True)
            for message, result in zip(messages, results, strict=True):
                if isinstance(result, BaseException):
                    self._postpone(message, result, now)
                elif result:
                    message.published_at = now
                    if message.is_sensitive:
                        message.body = {}
                else:
                    await session.delete(message)
        return len(messages) == self._batch_size

    async def _open_channel(self) -> None:
        connection = await self._broker.get()
        if self._channel is not None and not self._channel.is_closed and connection is self._connection:
            return
        channel = await connection.channel(on_return_raises=True)
        events = await channel.declare_exchange(EVENTS_EXCHANGE, ExchangeType.TOPIC, durable=True)
        # A topic exchange drops an event without a queue, so the queues of this process must exist first.
        for consumer in self._consumers:
            await consumer.declare(channel)
        self._exchanges = {EVENTS_EXCHANGE: events, TASKS_EXCHANGE: channel.default_exchange}
        self._connection, self._channel = connection, channel

    async def _publish(self, message: OutboxMessageORM) -> bool:
        is_task = message.exchange == TASKS_EXCHANGE
        expiration = MESSAGE_LIFETIME if is_task else None
        if expiration is not None and message.secret_expires_at is not None:
            remaining = message.secret_expires_at - datetime.now(UTC)
            if remaining <= timedelta(0):
                # The deadline passed after the batch was selected. Discard the body without publishing.
                return False
            expiration = min(expiration, remaining)
        await self._exchanges[message.exchange].publish(
            Message(
                body=json.dumps(message.body, ensure_ascii=False, separators=(",", ":")).encode(),
                content_type="application/json",
                type=message.message_type,
                # aio-pika matches returned messages by this id, so it must be unique within the channel.
                message_id=str(message.id),
                delivery_mode=DeliveryMode.PERSISTENT,
                # Core repeats or gives up a task without a result, so an old one is useless. An event is never sent
                # again, so it waits for its consumer. It carries no id of a person.
                expiration=expiration,
            ),
            routing_key=message.routing_key,
            # An event may have no consumers, but a task without its queue must not be lost.
            mandatory=is_task,
            timeout=self._confirm_timeout_seconds,
        )
        return True

    def _postpone(self, message: OutboxMessageORM, error: BaseException, now: datetime) -> None:
        message.attempts += 1
        message.last_error = type(error).__name__
        message.next_attempt_at = now + min(timedelta(seconds=2 ** min(message.attempts, 10)), MAX_RETRY_DELAY)
        logger.warning(
            "Outbox message was not published id=%s type=%s attempts=%s error=%s",
            message.id,
            message.message_type,
            message.attempts,
            message.last_error,
        )
