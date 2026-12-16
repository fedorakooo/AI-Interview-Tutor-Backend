import asyncio
import json
import logging
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import aio_pika
import pytest
import pytest_asyncio
from aio_pika.abc import AbstractChannel
from shared_models.messaging import CvAnalysisCompleted, CvAnalysisFailed, CvAnalysisFailedPayload, DelayedRetryPolicy
from sqlalchemy import insert, select, update
from src.application.use_cases.data_erasure import ERASED_OBJECT_KEY
from src.config import settings
from src.infrastructure.postgres.schemas.assessment_flow import (
    AssessmentCVUploadORM,
    CandidateAttemptORM,
    CandidateInvitationORM,
)
from src.infrastructure.postgres.schemas.vacancy import AssessmentTemplateORM, VacancyORM
from src.infrastructure.rabbitmq.cv_results_consumer import EVENTS_EXCHANGE, RESULT_LIFETIME, CVResultsConsumer

from tests.integration_tests.test_db import engine

SAMPLE = Path(__file__).resolve().parents[4] / "libs/contracts/tests/message_samples/CvAnalysisCompleted.v1.json"
WEEK = 7 * 24 * 60 * 60 * 1000

pytestmark = pytest.mark.asyncio


class Stand:
    """The consumer with its own queue, and the attempt of one candidate."""

    def __init__(self, channel: AbstractChannel, policy: DelayedRetryPolicy, cv_id: UUID) -> None:
        self.channel = channel
        self.policy = policy
        self.cv_id = cv_id

    async def publish(self, *events: CvAnalysisCompleted | CvAnalysisFailed | bytes) -> None:
        """Send the messages and wait until the consumer has handled all of them."""
        exchange = await self.channel.get_exchange(EVENTS_EXCHANGE)
        for event in events:
            if isinstance(event, bytes):
                await exchange.publish(aio_pika.Message(event), routing_key="cv_analysis.completed")
            else:
                await exchange.publish(aio_pika.Message(event.model_dump_json().encode()), routing_key=event.event_type)
        # The queue is read in order, so the rejected marker is the last message.
        marker = uuid4().hex.encode()
        await self.channel.default_exchange.publish(aio_pika.Message(marker), routing_key=self.policy.queue_name)
        dlq = await self.channel.get_queue(self.policy.dlq_name)
        async with asyncio.timeout(15):
            while True:
                message = await dlq.get(no_ack=True, fail=False)
                if message is None:
                    await asyncio.sleep(0.05)
                elif message.body == marker:
                    return
                else:
                    assert message.headers["x-dead-letter-reason"] == "invalid_format"

    def completed(self) -> CvAnalysisCompleted:
        event = json.loads(SAMPLE.read_text(encoding="utf-8"))
        event["payload"]["correlation_id"] = str(self.cv_id)
        return CvAnalysisCompleted.model_validate(event)

    def failed(self) -> CvAnalysisFailed:
        return CvAnalysisFailed(payload=CvAnalysisFailedPayload(correlation_id=self.cv_id, error_code="INVALID_PDF"))

    async def state(self) -> tuple[str, str | None, str, str | None]:
        async with engine.connect() as connection:
            row = await connection.execute(
                select(
                    AssessmentCVUploadORM.status,
                    AssessmentCVUploadORM.error_code,
                    CandidateAttemptORM.status,
                    CandidateAttemptORM.failure_code,
                ).join(CandidateAttemptORM, CandidateAttemptORM.id == AssessmentCVUploadORM.attempt_id)
            )
            return tuple(row.one())


@pytest_asyncio.fixture
async def stand(create_account, create_organization) -> AsyncIterator[Stand]:
    owner = await create_account()
    organization_id = await create_organization(owner)
    vacancy_id, template_id, invitation_id, attempt_id, cv_id = (uuid4() for _ in range(5))
    async with engine.begin() as connection:
        await connection.execute(
            insert(VacancyORM).values(
                id=vacancy_id,
                organization_id=organization_id,
                title="Backend Developer",
                job_description="Build services",
                seniority="middle",
                language="en",
                created_by=owner.id,
            )
        )
        await connection.execute(
            insert(AssessmentTemplateORM).values(
                id=template_id, vacancy_id=vacancy_id, version=1, snapshot={}, created_by=owner.id
            )
        )
        await connection.execute(
            insert(CandidateInvitationORM).values(
                id=invitation_id,
                organization_id=organization_id,
                vacancy_id=vacancy_id,
                template_id=template_id,
                template_version=1,
                token_hash="hash",
                candidate_email_normalized="candidate@example.com",
                expires_at=datetime.now(UTC) + timedelta(days=1),
                created_by=owner.id,
            )
        )
        await connection.execute(
            insert(CandidateAttemptORM).values(
                id=attempt_id,
                invitation_id=invitation_id,
                candidate_email_normalized="candidate@example.com",
                consent_version="v1",
                consented_at=datetime.now(UTC),
                status="cv_processing",
                cv_correlation_id=cv_id,
            )
        )
        await connection.execute(
            insert(AssessmentCVUploadORM).values(
                id=uuid4(), attempt_id=attempt_id, correlation_id=cv_id, s3_object_key="assessment-cvs/1.pdf"
            )
        )
    connection = await aio_pika.connect(settings.rabbitmq_settings.url)
    async with connection:
        channel = await connection.channel()
        policy = DelayedRetryPolicy(
            f"test.cv-results.{uuid4().hex}", delays=[timedelta(milliseconds=50)], message_ttl=RESULT_LIFETIME
        )
        consumer = CVResultsConsumer(logging.getLogger("test"), policy)
        await consumer.declare(channel)
        await consumer.start()
        try:
            yield Stand(channel, policy, cv_id)
        finally:
            await consumer.stop()
            for suffix in ("", ".dlq", ".retry.50ms"):
                await channel.queue_delete(policy.queue_name + suffix)


async def test_malformed_message_does_not_stop_the_consumer(stand: Stand) -> None:
    await stand.publish(b"{broken", b'{"event_type": "cv_analysis.completed"}', stand.completed())
    assert await stand.state() == ("completed", None, "ready", None)


async def test_late_failure_does_not_replace_the_result(stand: Stand) -> None:
    await stand.publish(stand.failed())
    assert await stand.state() == ("failed", "INVALID_PDF", "failed", "INVALID_PDF")
    await stand.publish(stand.completed(), stand.failed(), stand.completed())
    assert await stand.state() == ("completed", None, "ready", None)


async def test_late_result_does_not_move_a_started_interview_back(stand: Stand) -> None:
    await stand.publish(stand.failed())
    async with engine.begin() as connection:
        await connection.execute(update(CandidateAttemptORM).values(status="in_progress", failure_code=None))
    await stand.publish(stand.failed(), stand.completed())
    assert await stand.state() == ("completed", None, "in_progress", None)


async def test_erased_and_foreign_cvs_are_ignored(stand: Stand) -> None:
    before = await stand.state()
    foreign = CvAnalysisFailed(payload=CvAnalysisFailedPayload(correlation_id=uuid4(), error_code="INVALID_PDF"))
    async with engine.begin() as connection:
        await connection.execute(update(AssessmentCVUploadORM).values(s3_object_key=ERASED_OBJECT_KEY))
    await stand.publish(foreign, stand.completed())
    assert await stand.state() == before


async def test_queues_keep_the_cv_data_for_seven_days_at_most(monkeypatch: pytest.MonkeyPatch) -> None:
    name = f"test.cv-results.{uuid4().hex}"
    monkeypatch.setattr(settings.rabbitmq_settings, "cv_results_queue_name", name)
    connection = await aio_pika.connect(settings.rabbitmq_settings.url)
    async with connection:
        channel = await connection.channel()
        consumer = CVResultsConsumer(logging.getLogger("test"))
        await consumer.declare(channel)
        try:
            # RabbitMQ refuses a declaration with other arguments than the queue has.
            for queue_name in (name, f"{name}.dlq"):
                await channel.declare_queue(queue_name, durable=True, arguments={"x-message-ttl": WEEK})
        finally:
            await consumer.stop()
            for suffix in ("", ".dlq", ".retry.10000ms", ".retry.60000ms", ".retry.300000ms"):
                await channel.queue_delete(name + suffix)
