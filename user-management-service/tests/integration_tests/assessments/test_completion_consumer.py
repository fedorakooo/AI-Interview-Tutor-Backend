import asyncio
import logging
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import aio_pika
import pytest
import pytest_asyncio
from aio_pika.abc import AbstractChannel, AbstractIncomingMessage
from shared_models.assessment.contracts import AssessmentCompleted
from shared_models.messaging.delayed_retry import DelayedRetryPolicy
from src.config import settings
from src.infrastructure.rabbitmq.assessment_completed_consumer import AssessmentCompletedConsumer

DELAYS = [timedelta(milliseconds=delay) for delay in (50, 60, 70)]


@pytest_asyncio.fixture
async def channel() -> AsyncIterator[AbstractChannel]:
    connection = await aio_pika.connect(settings.rabbitmq_settings.url)
    async with connection:
        yield await connection.channel()


@pytest_asyncio.fixture
async def policy(channel: AbstractChannel) -> AsyncIterator[DelayedRetryPolicy]:
    policy = DelayedRetryPolicy(f"test.assessment-completed.{uuid4().hex}", delays=DELAYS)
    await policy.declare(channel)
    yield policy
    for suffix in ("", ".dlq", ".retry.50ms", ".retry.60ms", ".retry.70ms"):
        await channel.queue_delete(policy.queue_name + suffix)


@pytest.mark.asyncio
async def test_failed_completions_reach_the_dlq_and_the_consumer_continues(
    channel: AbstractChannel, policy: DelayedRetryPolicy
) -> None:
    unknown_attempt = AssessmentCompleted(
        event_id=uuid4(),
        occurred_at=datetime.now(UTC),
        correlation_id=uuid4(),
        organization_id=uuid4(),
        vacancy_id=uuid4(),
        invitation_id=uuid4(),
        attempt_id=uuid4(),
        session_id="session",
        report_reference="interview-report:session",
        report_version=1,
    )
    bodies = [b'{"attempt_id": "broken"}', unknown_attempt.model_dump_json().encode()]
    for body in bodies:
        await channel.default_exchange.publish(aio_pika.Message(body), routing_key=policy.queue_name)

    consumer = AssessmentCompletedConsumer(logging.getLogger("test"), policy)
    await consumer.start()
    try:
        dlq = await channel.get_queue(policy.dlq_name)
        dead: list[AbstractIncomingMessage] = []
        async with asyncio.timeout(10):
            while len(dead) < len(bodies):
                if message := await dlq.get(no_ack=True, fail=False):
                    dead.append(message)
                await asyncio.sleep(0.05)
    finally:
        await consumer.stop()

    assert [message.body for message in dead] == bodies
    assert [(message.headers["x-dead-letter-reason"], message.headers["x-retry-count"]) for message in dead] == [
        ("invalid_format", 0),
        ("AssessmentFlowError", 3),
    ]
