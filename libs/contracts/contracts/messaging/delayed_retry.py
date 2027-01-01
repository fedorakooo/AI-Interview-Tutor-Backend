import logging
import traceback
from collections.abc import Awaitable, Callable, Sequence
from datetime import timedelta

from aio_pika import DeliveryMode, Message
from aio_pika.abc import AbstractChannel, AbstractIncomingMessage, AbstractQueue

from contracts.messaging.retry_policy import (
    DLQ_ALERT_MARKER,
    DLQ_ORIGINAL_QUEUE_HEADER,
    DLQ_REASON_HEADER,
    MAX_RETRIES,
    RETRY_HEADER,
    get_retry_count,
)

logger = logging.getLogger(__name__)

DEFAULT_RETRY_DELAYS = (timedelta(seconds=10), timedelta(minutes=1), timedelta(minutes=5))

# No dead-letter queue keeps a message longer, because it can lead to a person. The limit travels with the message:
# RabbitMQ refuses to give an existing queue the argument "x-message-ttl", so an update of the services would stop.
# The broker drops this limit when a retry returns to the main queue. The policy in docker-compose.yaml covers it.
MESSAGE_LIFETIME = timedelta(days=7)


class RejectedMessageError(Exception):
    """The message can never be processed, so it goes to the dead-letter queue without retries."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def describe_error(error: BaseException) -> str:
    """Return the error type and its code locations. The text is left out because it can quote message content."""
    return f"{type(error).__name__}\n{''.join(traceback.format_tb(error.__traceback__))}"


class DelayedRetryPolicy:
    """Retries a failed message later without holding the consumer, then moves it to the dead-letter queue.

    A failed message waits in ``<queue>.retry.<delay>``. The time to live of that queue is the delay, and an expired
    message returns to the main queue. Every delay has its own queue, because messages expire only at the head.
    The delay is a part of the name because RabbitMQ refuses to change the arguments of an existing queue.

    Pass a channel with publisher confirms and ``on_return_raises=True``, or a failed move can lose the message.
    """

    def __init__(
        self,
        queue_name: str,
        *,
        delays: Sequence[timedelta] = DEFAULT_RETRY_DELAYS,
        message_ttl: timedelta | None = None,
    ) -> None:
        """``message_ttl`` limits how long the main and dead-letter queues keep a message.

        It is an argument of the queues, so only a new queue can get it. A dead letter expires without it as well.
        """
        if len(delays) > MAX_RETRIES:
            raise ValueError(f"At most {MAX_RETRIES} retries are allowed")
        self.queue_name = queue_name
        self.dlq_name = f"{queue_name}.dlq"
        self._delays = tuple(_to_milliseconds(delay) for delay in delays)
        self._arguments = {"x-message-ttl": _to_milliseconds(message_ttl)} if message_ttl else None

    async def declare(self, channel: AbstractChannel) -> AbstractQueue:
        """Create the main, retry and dead-letter queues and return the main one."""
        dead_letters = await channel.declare_queue(self.dlq_name, durable=True, arguments=self._arguments)
        if self._arguments is None:
            await self._limit_old_dead_letters(channel, dead_letters)
        for delay in self._delays:
            await channel.declare_queue(
                self._get_retry_queue_name(delay),
                durable=True,
                arguments={
                    "x-message-ttl": delay,
                    "x-dead-letter-exchange": "",
                    "x-dead-letter-routing-key": self.queue_name,
                },
            )
        return await channel.declare_queue(self.queue_name, durable=True, arguments=self._arguments)

    async def process(
        self,
        channel: AbstractChannel,
        message: AbstractIncomingMessage,
        handle: Callable[[bytes], Awaitable[None]],
    ) -> None:
        """Handle the message and acknowledge it after its result or its copy in another queue is safe."""
        retry_count = get_retry_count(message.headers)
        try:
            await handle(message.body)
        except RejectedMessageError as error:
            await self._move_to_dlq(channel, message, error.reason, retry_count)
        except Exception as error:
            logger.warning(
                "Message processing failed queue=%s retry_count=%s error=%s",
                self.queue_name,
                retry_count,
                describe_error(error),
            )
            if retry_count < len(self._delays):
                await self._publish(
                    channel,
                    message,
                    self._get_retry_queue_name(self._delays[retry_count]),
                    {RETRY_HEADER: retry_count + 1},
                )
            else:
                await self._move_to_dlq(channel, message, type(error).__name__, retry_count)
        await message.ack()

    async def _limit_old_dead_letters(self, channel: AbstractChannel, queue: AbstractQueue) -> None:
        """An older version left them without a lifetime, and no policy of the broker reaches a stored message.

        RabbitMQ deletes expired messages only at the head, so one of them would keep all the later ones.
        """
        while (message := await queue.get(fail=False)) is not None:
            if message.expiration is not None:
                await message.nack()
                break
            copy = Message(
                body=message.body,
                headers=message.headers,
                content_type=message.content_type,
                correlation_id=message.correlation_id,
                message_id=message.message_id,
                type=message.type,
                delivery_mode=DeliveryMode.PERSISTENT,
                expiration=MESSAGE_LIFETIME,
            )
            await _publish_copy(channel, copy, self.dlq_name)
            await message.ack()

    def _get_retry_queue_name(self, delay: int) -> str:
        return f"{self.queue_name}.retry.{delay}ms"

    async def _move_to_dlq(
        self, channel: AbstractChannel, message: AbstractIncomingMessage, reason: str, retry_count: int
    ) -> None:
        headers = {
            DLQ_REASON_HEADER: reason,
            DLQ_ORIGINAL_QUEUE_HEADER: self.queue_name,
            RETRY_HEADER: retry_count,
        }
        await self._publish(channel, message, self.dlq_name, headers, expiration=MESSAGE_LIFETIME)
        logger.error(
            "%s message sent to DLQ queue=%s reason=%s original_queue=%s retry_count=%s",
            DLQ_ALERT_MARKER,
            self.dlq_name,
            reason,
            self.queue_name,
            retry_count,
        )

    async def _publish(
        self,
        channel: AbstractChannel,
        message: AbstractIncomingMessage,
        queue_name: str,
        headers: dict[str, str | int],
        expiration: timedelta | None = None,
    ) -> None:
        # The broker adds its own "x-" headers on the way through a retry queue.
        kept_headers = {name: value for name, value in (message.headers or {}).items() if not name.startswith("x-")}
        copy = Message(
            body=message.body,
            headers={**kept_headers, **headers},
            content_type=message.content_type,
            correlation_id=message.correlation_id,
            message_id=message.message_id,
            type=message.type,
            delivery_mode=DeliveryMode.PERSISTENT,
            expiration=expiration,
        )
        await _publish_copy(channel, copy, queue_name)


async def _publish_copy(channel: AbstractChannel, copy: Message, queue_name: str) -> None:
    # aio-pika raises for returns and negative confirms, but returns None when confirms are disabled.
    confirmation = await channel.default_exchange.publish(copy, routing_key=queue_name, mandatory=True, timeout=10)
    if confirmation is None:
        raise ConnectionError("Queue transfer requires publisher confirms")


def _to_milliseconds(delay: timedelta) -> int:
    return int(delay.total_seconds() * 1000)
