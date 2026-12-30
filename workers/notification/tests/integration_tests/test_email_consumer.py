import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import aio_pika
import asyncpg
import pytest
import pytest_asyncio
from aio_pika.abc import AbstractChannel, AbstractIncomingMessage
from src.adapters.delivery_repository import PostgresDeliveryRepository
from src.adapters.email_consumer import EmailConsumer
from src.application.send_email import SendEmail
from src.config import RabbitMQSettings
from src.domain.entities import Email
from src.domain.errors import PermanentSendError, TemporarySendError
from src.domain.interfaces import IEmailSender

from tests.fakes import ADDRESS, SECRET, FakeSender, reset_request

DELAYS = (timedelta(milliseconds=200), timedelta(milliseconds=400))
WEEK_MS = 7 * 24 * 3600 * 1000


async def wait_until(condition: Callable[[], Awaitable[bool]], timeout_seconds: float = 10) -> None:
    async with asyncio.timeout(timeout_seconds):
        while not await condition():
            await asyncio.sleep(0.05)


class Worker:
    """A running consumer with real storage and a real broker."""

    def __init__(self, pool: asyncpg.Pool, channel: AbstractChannel, settings: RabbitMQSettings) -> None:
        self.pool, self.channel, self.settings = pool, channel, settings
        self.started: list[tuple[EmailConsumer, asyncio.Task[None]]] = []

    @property
    def queue(self) -> str:
        return self.settings.send_email_queue_name

    @property
    def queues(self) -> list[str]:
        delays = [f"{self.queue}.retry.{int(delay.total_seconds() * 1000)}ms" for delay in DELAYS]
        return [self.queue, f"{self.queue}.dlq", *delays]

    async def start(self, sender: IEmailSender) -> EmailConsumer:
        send_email = SendEmail(PostgresDeliveryRepository(self.pool), sender)
        consumer = EmailConsumer(self.settings, send_email, DELAYS)
        self.started.append((consumer, asyncio.create_task(consumer.run())))
        return consumer

    async def publish(self, body: bytes) -> None:
        # The same arguments as in production, so this also checks that a producer may declare the queue first.
        await self.channel.declare_queue(self.queue, durable=True, arguments={"x-message-ttl": WEEK_MS})
        await self.channel.default_exchange.publish(aio_pika.Message(body), routing_key=self.queue)

    async def dead_letter(self) -> AbstractIncomingMessage:
        queue = await self.channel.declare_queue(
            f"{self.queue}.dlq", durable=True, arguments={"x-message-ttl": WEEK_MS}
        )
        return await queue.get(no_ack=True, timeout=10, fail=True)

    async def states(self) -> list[tuple[str, int, str | None]]:
        rows = await self.pool.fetch("SELECT status, attempts, error_code FROM notification.deliveries")
        return [tuple(row) for row in rows]

    async def wait_for(self, *states: tuple[str, int, str | None]) -> None:
        async def is_reached() -> bool:
            return await self.states() == list(states)

        await wait_until(is_reached)


@pytest_asyncio.fixture
async def worker(pool: asyncpg.Pool) -> AsyncIterator[Worker]:
    settings = RabbitMQSettings(send_email_queue_name=f"test.send-email.{uuid4()}")
    connection = await aio_pika.connect(
        host=settings.host,
        port=settings.port,
        login=settings.user,
        password=settings.password.get_secret_value(),
    )
    async with connection:
        channel = await connection.channel()
        worker = Worker(pool, channel, settings)
        yield worker
        for consumer, task in worker.started:
            await consumer.stop(task)
        for name in worker.queues:
            await channel.queue_delete(name)


async def test_expired_reset_is_acknowledged_and_legacy_requests_still_send(worker: Worker) -> None:
    sender = FakeSender()
    await worker.start(sender)
    expired = reset_request(expires_at=datetime.now(UTC) - timedelta(minutes=1))
    await worker.publish(expired.model_dump_json().encode())
    await worker.wait_for(("failed", 1, "Expired"))
    assert sender.calls == 0

    await worker.publish(reset_request().model_dump_json(exclude_none=True).encode())

    async def is_sent() -> bool:
        return len(sender.sent) == 1

    await wait_until(is_sent)
    for name in worker.queues[1:]:
        queue = await worker.channel.declare_queue(name, passive=True)
        assert queue.declaration_result.message_count == 0


async def test_temporary_error_is_repeated_later_without_a_second_email(
    worker: Worker, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger="src")
    sender = FakeSender(TemporarySendError("Throttling"))
    await worker.start(sender)
    body = reset_request().model_dump_json().encode()
    await worker.publish(body)
    await worker.wait_for(("sent", 2, None))
    await worker.publish(body)

    async def is_skipped() -> bool:
        return "Skipped an email" in caplog.text

    await wait_until(is_skipped)
    assert sender.calls == 2 and len(sender.sent) == 1
    assert SECRET not in caplog.text and ADDRESS not in caplog.text


async def test_lasting_temporary_error_ends_in_the_dead_letter_queue(
    worker: Worker, caplog: pytest.LogCaptureFixture
) -> None:
    sender = FakeSender(*(TemporarySendError("ServiceUnavailable") for _ in range(10)))
    await worker.start(sender)
    await worker.publish(reset_request().model_dump_json().encode())
    await worker.wait_for(("failed", 3, "ServiceUnavailable"))

    async def is_dead() -> bool:
        return "DLQ_ALERT" in caplog.text

    await wait_until(is_dead)
    assert (await worker.dead_letter()).headers["x-retry-count"] == 2
    assert sender.calls == 3
    assert SECRET not in caplog.text and ADDRESS not in caplog.text


async def test_permanent_and_format_errors_go_to_the_dead_letter_queue_at_once(
    worker: Worker, caplog: pytest.LogCaptureFixture
) -> None:
    sender = FakeSender(PermanentSendError("MessageRejected"))
    await worker.start(sender)
    good = reset_request().model_dump_json()
    await worker.publish(good.encode())
    await worker.publish(good.replace("password_reset", "unknown_template").encode())
    # The next message shows that the rejected ones do not block the queue.
    await worker.publish(reset_request().model_dump_json().encode())

    async def is_sent() -> bool:
        return len(sender.sent) == 1

    await wait_until(is_sent)
    reasons = [(await worker.dead_letter()).headers["x-dead-letter-reason"] for _ in range(2)]
    assert reasons == ["MessageRejected", "invalid_format"]
    assert SECRET not in caplog.text and ADDRESS not in caplog.text


async def test_secrets_do_not_stay_in_the_queues(worker: Worker) -> None:
    """RabbitMQ refuses to declare an existing queue with another time to live."""
    await worker.start(FakeSender())
    await worker.publish(reset_request().model_dump_json().encode())
    await worker.wait_for(("sent", 1, None))
    for name in (worker.queue, f"{worker.queue}.dlq"):
        await worker.channel.declare_queue(name, durable=True, arguments={"x-message-ttl": WEEK_MS})


async def test_stop_waits_for_the_email_that_is_being_sent(worker: Worker) -> None:
    class SlowSender(IEmailSender):
        def __init__(self) -> None:
            self.started = asyncio.Event()

        async def send(self, to: str, email: Email) -> None:
            self.started.set()
            await asyncio.sleep(0.5)

    sender = SlowSender()
    consumer = await worker.start(sender)
    await worker.publish(reset_request().model_dump_json().encode())
    await sender.started.wait()
    [(_, task)] = worker.started
    await consumer.stop(task)
    assert await worker.states() == [("sent", 1, None)]
