import asyncio
import logging
from collections.abc import Sequence
from datetime import timedelta
from functools import partial

from aio_pika.abc import AbstractChannel, AbstractIncomingMessage
from pydantic import BaseModel, ValidationError
from shared_models.messaging import (
    DEFAULT_RETRY_DELAYS,
    DelayedRetryPolicy,
    RejectedMessageError,
    get_retry_count,
)
from shared_models.messaging.delayed_retry import describe_error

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
        self._queue_name = queue_name
        self._task_type = task_type
        self._handler = handler
        self._retry_count = len(retry_delays)
        self._parallel_tasks = parallel_tasks
        self._retry_policy = DelayedRetryPolicy(queue_name, delays=retry_delays)

    async def run(self) -> None:
        """Consume until the task is cancelled, and connect again after every failure."""
        failures = 0
        while True:
            try:
                await self._consume()
                failures = 0
            except Exception as error:
                failures += 1
                details = describe_error(error) if failures == 1 else type(error).__name__
                logger.warning("Consumer failed failures=%s error=%s", failures, details)
            await asyncio.sleep(min(2**failures, 10))

    async def _consume(self) -> None:
        async with await connect(self._settings) as connection:
            channel = await connection.channel(on_return_raises=True)
            await channel.set_qos(prefetch_count=self._parallel_tasks)
            queue = await self._retry_policy.declare(channel)
            logger.info("Consumer started queue=%s", queue.name)
            async with asyncio.TaskGroup() as tasks, queue.iterator() as messages:
                async for message in messages:
                    tasks.create_task(self._process(channel, message))
        logger.warning("Consumer lost its connection queue=%s", self._queue_name)

    async def _process(self, channel: AbstractChannel, message: AbstractIncomingMessage) -> None:
        is_last_attempt = get_retry_count(message.headers) >= self._retry_count
        await self._retry_policy.process(channel, message, partial(self._handle, is_last_attempt=is_last_attempt))

    async def _handle(self, body: bytes, *, is_last_attempt: bool) -> None:
        try:
            task = self._task_type.model_validate_json(body)
        except ValidationError:
            raise RejectedMessageError("invalid_format") from None
        await self._handler(task, is_last_attempt=is_last_attempt)
