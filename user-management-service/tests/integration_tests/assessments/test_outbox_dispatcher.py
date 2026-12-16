import logging
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import aio_pika
import pytest
import pytest_asyncio
from aio_pika.abc import AbstractChannel, AbstractQueue
from shared_models.assessment.contracts import EmployerNotificationRequested
from shared_models.messaging.hiring_events import CandidateAssessmentCompleted
from shared_models.messaging.send_email import EmailCategory, EmailTemplate, SendEmailRequested
from sqlalchemy import insert, select, update
from src.application.mappers.candidate_feedback_email import CANDIDATE_FEEDBACK_EVENT_TYPE
from src.config import settings
from src.infrastructure.postgres.schemas.assessment_flow import (
    AssessmentOutboxORM,
    CandidateAttemptORM,
    CandidateInvitationORM,
)
from src.infrastructure.postgres.schemas.vacancy import AssessmentTemplateORM, VacancyORM
from src.infrastructure.rabbitmq.assessment_outbox_dispatcher import AssessmentOutboxDispatcher

from tests.integration_tests.test_db import engine

CANDIDATE_EMAIL = "candidate@example.com"
EVENT_TYPE = "candidate_assessment.completed"


@pytest_asyncio.fixture
async def channel() -> AsyncIterator[AbstractChannel]:
    connection = await aio_pika.connect(settings.rabbitmq_settings.url)
    async with connection:
        yield await connection.channel()


@pytest.fixture(autouse=True)
def email_queue(monkeypatch: pytest.MonkeyPatch) -> str:
    """The name of the queue of the worker. The worker has not created it yet."""
    name = f"test.send-email.{uuid4().hex}"
    monkeypatch.setattr(settings.rabbitmq_settings, "send_email_queue_name", name)
    return name


@pytest_asyncio.fixture
async def dispatcher() -> AsyncIterator[AssessmentOutboxDispatcher]:
    dispatcher = AssessmentOutboxDispatcher(logging.getLogger("test"))
    yield dispatcher
    await dispatcher.stop()


async def store(event_type: str, event_id: UUID, payload: dict) -> None:
    async with engine.begin() as connection:
        await connection.execute(
            insert(AssessmentOutboxORM).values(id=uuid4(), event_id=event_id, event_type=event_type, payload=payload)
        )


async def outbox() -> tuple[str, str | None]:
    async with engine.begin() as connection:
        row = (await connection.execute(select(AssessmentOutboxORM.status, AssessmentOutboxORM.last_error))).one()
        return row.status, row.last_error


async def receive(queue: AbstractQueue) -> bytes:
    message = await queue.get(no_ack=True)
    assert message is not None
    return message.body


@pytest_asyncio.fixture
async def attempt_id(create_account, create_organization) -> UUID:
    owner = await create_account()
    organization_id = await create_organization(owner)
    vacancy_id, template_id, invitation_id, attempt_id = uuid4(), uuid4(), uuid4(), uuid4()
    async with engine.begin() as connection:
        await connection.execute(
            insert(VacancyORM).values(
                id=vacancy_id,
                organization_id=organization_id,
                created_by=owner.id,
                title="Backend Developer",
                job_description="Build services",
                seniority="middle",
                language="en",
            )
        )
        await connection.execute(
            insert(AssessmentTemplateORM).values(
                id=template_id,
                vacancy_id=vacancy_id,
                version=1,
                snapshot={},
                created_by=owner.id,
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
                candidate_email_normalized=CANDIDATE_EMAIL,
                expires_at=datetime.now(UTC) + timedelta(days=1),
                created_by=owner.id,
            )
        )
        await connection.execute(
            insert(CandidateAttemptORM).values(
                id=attempt_id,
                invitation_id=invitation_id,
                candidate_email_normalized=CANDIDATE_EMAIL,
                consent_version="v1",
                consented_at=datetime.now(UTC),
            )
        )
    return attempt_id


@pytest.mark.asyncio
async def test_completion_becomes_an_event_for_platform_core(
    channel: AbstractChannel, dispatcher: AssessmentOutboxDispatcher
) -> None:
    request = EmployerNotificationRequested(
        event_id=uuid4(),
        occurred_at=datetime.now(UTC),
        correlation_id=uuid4(),
        organization_id=uuid4(),
        vacancy_id=uuid4(),
        invitation_id=uuid4(),
        attempt_id=uuid4(),
        report_version=1,
    )
    exchange = await channel.declare_exchange("platform.events", aio_pika.ExchangeType.TOPIC, durable=True)
    queue = await channel.declare_queue(exclusive=True)
    await queue.bind(exchange, EVENT_TYPE)
    await store("employer_notification_requested.v1", request.event_id, request.model_dump(mode="json"))

    assert await dispatcher.dispatch_once() == 1

    event = CandidateAssessmentCompleted.model_validate_json(await receive(queue))
    assert (event.event_id, event.workspace_id) == (request.event_id, request.organization_id)
    assert (event.payload.organization_id, event.payload.attempt_id) == (request.organization_id, request.attempt_id)
    assert await outbox() == ("published", None)
    assert await dispatcher.dispatch_once() == 0


@pytest.mark.asyncio
async def test_approved_feedback_waits_for_the_worker_and_keeps_its_message_id(
    channel: AbstractChannel, dispatcher: AssessmentOutboxDispatcher, email_queue: str, attempt_id: UUID
) -> None:
    event_id = uuid4()
    await store(CANDIDATE_FEEDBACK_EVENT_TYPE, event_id, {"attempt_id": str(attempt_id), "body": "Well done"})

    await dispatcher.dispatch_once()
    assert await outbox() == ("pending", "PublishError")

    # The worker creates its queue with arguments that this service does not know.
    queue = await channel.declare_queue(email_queue, exclusive=True, arguments={"x-message-ttl": 60_000})
    for _ in range(2):
        await dispatcher.dispatch_once()
        assert await outbox() == ("published", None)
        email = SendEmailRequested.model_validate_json(await receive(queue))
        assert (email.message_id, email.to, email.template, email.category) == (
            event_id,
            CANDIDATE_EMAIL,
            EmailTemplate.CANDIDATE_FEEDBACK,
            EmailCategory.SERVICE,
        )
        assert email.params == {"text": "Well done"}
        # The service stopped before it stored the result, so it publishes the email again.
        async with engine.begin() as connection:
            await connection.execute(update(AssessmentOutboxORM).values(status="pending"))
