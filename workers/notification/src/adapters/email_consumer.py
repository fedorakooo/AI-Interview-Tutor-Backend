import asyncio
import logging
from collections.abc import Sequence
from datetime import timedelta
from functools import partial

import aio_pika
from contracts.messaging.delayed_retry import (
    DEFAULT_RETRY_DELAYS,
    DelayedRetryPolicy,
    RejectedMessageError,
)
from contracts.messaging.retry_policy import get_retry_count
from contracts.messaging.send_email import SendEmailRequested
from contracts.messaging.worker_consumer import reconnect
from pydantic import ValidationError

from src.application.send_email import SendEmail
from src.config import RabbitMQSettings
from src.domain.errors import PermanentSendError

logger = logging.getLogger(__name__)

# The queue and its dead-letter queue hold links with tokens, so RabbitMQ deletes their messages after this time.
# It equals the longest lifetime of a link, the one of an invitation.
MESSAGE_TTL = timedelta(days=7)


class EmailConsumer:
    """Processes requests one by one. Run more workers to send faster."""

    def __init__(
        self,
        settings: RabbitMQSettings,
        send_email: SendEmail,
        retry_delays: Sequence[timedelta] = DEFAULT_RETRY_DELAYS,
    ) -> None:
        self._settings = settings
        self._send_email = send_email
        self._retry_count = len(retry_delays)
        self._retry_policy = DelayedRetryPolicy(
            settings.send_email_queue_name, delays=retry_delays, message_ttl=MESSAGE_TTL
        )
        self._is_busy = asyncio.Lock()

    async def run(self) -> None:
        """Consume until the task is cancelled, and connect again after every failure."""
        await reconnect(self._retry_policy.queue_name, self._consume)

    async def stop(self, task: asyncio.Task[None], *, grace_seconds: float = 60) -> None:
        """Allow the current attempt to finish within the delivery reservation, then cancel the consumer."""
        try:
            async with asyncio.timeout(grace_seconds):
                await self._is_busy.acquire()
                self._is_busy.release()
        except TimeoutError:
            logger.warning("Email delivery exceeded the shutdown grace period")
        finally:
            task.cancel()
            await asyncio.wait((task,))
            if not task.cancelled():
                task.result()

    async def _consume(self) -> None:
        connection = await aio_pika.connect(
            host=self._settings.host,
            port=self._settings.port,
            login=self._settings.user,
            password=self._settings.password.get_secret_value(),
            timeout=5,
            heartbeat=30,
        )
        async with connection:
            channel = await connection.channel(on_return_raises=True)
            await channel.set_qos(prefetch_count=1)
            queue = await self._retry_policy.declare(channel)
            logger.info("Consumer started queue=%s", queue.name)
            async with queue.iterator() as messages:
                async for message in messages:
                    async with self._is_busy:
                        is_last = get_retry_count(message.headers) >= self._retry_count
                        await self._retry_policy.process(
                            channel, message, partial(self._handle, is_last_attempt=is_last)
                        )

    async def _handle(self, body: bytes, *, is_last_attempt: bool) -> None:
        try:
            request = SendEmailRequested.model_validate_json(body)
        except ValidationError:
            raise RejectedMessageError("invalid_format") from None
        try:
            await self._send_email(request, is_last_attempt=is_last_attempt)
        except PermanentSendError as error:
            raise RejectedMessageError(error.code) from None
