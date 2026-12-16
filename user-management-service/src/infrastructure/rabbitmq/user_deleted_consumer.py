"""Delete the CV files of the accounts that Platform Core has deleted."""

import asyncio
import logging

import aio_pika
from pydantic import ValidationError
from shared_models.messaging.delayed_retry import DelayedRetryPolicy, RejectedMessageError, describe_error
from shared_models.messaging.user_deleted import UserDeletedMessage

from src.application.use_cases.cv.upload_cv_use_case import user_cv_prefix
from src.config import settings
from src.domain.interfaces.storage.s3_client import IS3Client


class UserDeletedConsumer:
    """TEMP(step-3.5): Platform Core deletes the files itself when it owns the CV uploads."""

    def __init__(self, logger: logging.Logger, s3_client: IS3Client, retry_policy: DelayedRetryPolicy | None = None):
        self.logger = logger
        self._s3_client = s3_client
        self._retry_policy = retry_policy or DelayedRetryPolicy(settings.rabbitmq_settings.user_deleted_queue_name)
        self._task: asyncio.Task | None = None

    async def start(self) -> None:
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    async def _run(self) -> None:
        while True:
            try:
                await self._consume_loop()
            except Exception as error:
                self.logger.error("Deleted account consumer failed: %s", describe_error(error))
            await asyncio.sleep(1)

    async def _consume_loop(self) -> None:
        connection = await aio_pika.connect_robust(settings.rabbitmq_settings.url)
        async with connection:
            channel = await connection.channel(on_return_raises=True)
            await channel.set_qos(prefetch_count=5)
            queue = await self._retry_policy.declare(channel)
            async with queue.iterator() as queue_iter:
                async for message in queue_iter:
                    await self._retry_policy.process(channel, message, self._handle_message)

    async def _handle_message(self, payload: bytes) -> None:
        try:
            message = UserDeletedMessage.model_validate_json(payload)
        except ValidationError:
            raise RejectedMessageError("invalid_format") from None
        await self._s3_client.delete_prefix(user_cv_prefix(message.user_id))
        self.logger.info("Deleted the CV files of a deleted account user_id=%s", message.user_id)
