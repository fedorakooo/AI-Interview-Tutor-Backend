import logging
from collections.abc import Sequence
from datetime import timedelta
from functools import partial

from aio_pika.abc import AbstractChannel, AbstractIncomingMessage
from contracts.messaging import (
    DEFAULT_RETRY_DELAYS,
    DelayedRetryPolicy,
    RejectedMessageError,
    get_retry_count,
)
from contracts.messaging.worker_consumer import consume_parallel, reconnect
from pydantic import BaseModel, ValidationError

from src.adapters.broker import connect
from src.application.interfaces import ITaskHandler
from src.config import RabbitMQSettings

logger = logging.getLogger(__name__)


class TaskConsumer[TaskT: BaseModel]:
    """Reads one queue and processes several of its tasks at once.

    An unfinished task returns to the queue when the worker stops.
    """

    def __init__(
        self,
        settings: RabbitMQSettings,
        queue_name: str,
        task_type: type[TaskT],
        handler: ITaskHandler[TaskT],
        retry_delays: Sequence[timedelta] = DEFAULT_RETRY_DELAYS,
        parallel_tasks: int = 5,
    ) -> None:
        self._settings = settings
        self._task_type = task_type
        self._handler = handler
        self._retry_count = len(retry_delays)
        self._parallel_tasks = parallel_tasks
        self._retry_policy = DelayedRetryPolicy(queue_name, delays=retry_delays)

    async def run(self) -> None:
        """Consume until the task is cancelled, and connect again after every failure."""
        await reconnect(self._retry_policy.queue_name, self._consume)

    async def _consume(self) -> None:
        async with await connect(self._settings) as connection:
            channel = await connection.channel(on_return_raises=True)
            await channel.set_qos(prefetch_count=self._parallel_tasks)
            queue = await self._retry_policy.declare(channel)
            logger.info("Consumer started queue=%s", queue.name)
            await consume_parallel(queue, partial(self._process, channel))

    async def _process(self, channel: AbstractChannel, message: AbstractIncomingMessage) -> None:
        is_last_attempt = get_retry_count(message.headers) >= self._retry_count
        await self._retry_policy.process(channel, message, partial(self._handle, is_last_attempt=is_last_attempt))

    async def _handle(self, body: bytes, *, is_last_attempt: bool) -> None:
        try:
            task = self._task_type.model_validate_json(body)
        except ValidationError:
            raise RejectedMessageError("invalid_format") from None
        await self._handler(task, is_last_attempt=is_last_attempt)
