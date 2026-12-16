import asyncio
import logging
from datetime import timedelta
from uuid import uuid4

import aio_pika
import pytest
from shared_models.messaging.delayed_retry import DelayedRetryPolicy
from shared_models.messaging.user_deleted import UserDeletedMessage
from src.config import settings
from src.domain.interfaces.storage.s3_client import IS3Client
from src.infrastructure.rabbitmq.user_deleted_consumer import UserDeletedConsumer


class Storage(IS3Client):
    """Fails once, like a storage that is not reachable for a moment."""

    def __init__(self, *keys: str) -> None:
        self.keys = list(keys)
        self.failures = 1

    async def put_object(self, key: str, body: bytes, content_type: str) -> None:
        self.keys.append(key)

    async def delete_object(self, key: str) -> None:
        self.keys.remove(key)

    async def delete_prefix(self, prefix: str) -> None:
        if self.failures:
            self.failures -= 1
            raise ConnectionError("storage")
        self.keys = [key for key in self.keys if not key.startswith(prefix)]


@pytest.mark.asyncio
async def test_cv_files_of_a_deleted_account_are_deleted() -> None:
    deleted, other = uuid4(), uuid4()
    storage = Storage(f"cvs/{deleted}/1.pdf", f"cvs/{deleted}/2.pdf", f"cvs/{other}/3.pdf")
    policy = DelayedRetryPolicy(f"test.user-deleted.{uuid4().hex}", delays=[timedelta(milliseconds=50)])
    connection = await aio_pika.connect(settings.rabbitmq_settings.url)
    async with connection:
        channel = await connection.channel()
        await policy.declare(channel)
        consumer = UserDeletedConsumer(logging.getLogger("test"), storage, policy)
        await consumer.start()
        try:
            for body in (b'{"user_id": "broken"}', UserDeletedMessage(user_id=deleted).model_dump_json().encode()):
                await channel.default_exchange.publish(aio_pika.Message(body), routing_key=policy.queue_name)
            async with asyncio.timeout(10):
                while len(storage.keys) > 1:
                    await asyncio.sleep(0.05)
            dlq = await channel.get_queue(policy.dlq_name)
            rejected = await dlq.get(no_ack=True)
            assert rejected is not None and rejected.headers["x-dead-letter-reason"] == "invalid_format"
        finally:
            await consumer.stop()
            for suffix in ("", ".dlq", ".retry.50ms"):
                await channel.queue_delete(policy.queue_name + suffix)
    assert storage.keys == [f"cvs/{other}/3.pdf"]
