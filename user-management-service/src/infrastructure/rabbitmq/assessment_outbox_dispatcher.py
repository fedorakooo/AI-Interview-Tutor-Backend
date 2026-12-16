"""Publish the messages of the durable assessment outbox."""

import asyncio
import logging
from uuid import UUID

from shared_models.assessment.contracts import EmployerNotificationRequested
from shared_models.messaging.hiring_events import CandidateAssessmentCompleted, CandidateAssessmentCompletedPayload
from shared_models.messaging.send_email import SendEmailRequested
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.application.mappers.candidate_feedback_email import (
    CANDIDATE_FEEDBACK_EVENT_TYPE,
    build_candidate_feedback_email,
)
from src.config import settings
from src.infrastructure.postgres.repositories.assessment_repository import AssessmentPostgresRepository
from src.infrastructure.postgres.repositories.organization_repository import OrganizationPostgresRepository
from src.infrastructure.postgres.repositories.user_repository import UserPostgresRepository
from src.infrastructure.postgres.repositories.vacancy_repository import VacancyPostgresRepository
from src.infrastructure.postgres.schemas.assessment_flow import AssessmentOutboxORM
from src.infrastructure.postgres.uow import SqlAlchemyUnitOfWork
from src.infrastructure.rabbitmq.outbox_publisher import OutboxPublisher


class AssessmentOutboxDispatcher:
    """At-least-once dispatcher; consumers must deduplicate by ``event_id``."""

    def __init__(self, logger: logging.Logger, poll_interval_seconds: float = 1.0):
        self.logger = logger
        self._poll_interval_seconds = poll_interval_seconds
        self._task: asyncio.Task | None = None
        self._engine = create_async_engine(settings.postgres_settings.url)
        self._session_factory = async_sessionmaker(bind=self._engine, expire_on_commit=False)
        self._publisher = OutboxPublisher(settings.rabbitmq_settings.url)

    def _uow(self, session: AsyncSession) -> SqlAlchemyUnitOfWork:
        return SqlAlchemyUnitOfWork(
            session=session,
            user_repository=UserPostgresRepository(session),
            organization_repository=OrganizationPostgresRepository(session),
            vacancy_repository=VacancyPostgresRepository(session),
            assessment_repository=AssessmentPostgresRepository(session),
        )

    async def start(self) -> None:
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        await self._engine.dispose()

    async def _run(self) -> None:
        while True:
            try:
                await self.dispatch_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                # Payloads may carry business identifiers; avoid dumping them
                # into logs while the row remains retryable in PostgreSQL.
                self.logger.exception("Assessment outbox dispatch failed")
            await asyncio.sleep(self._poll_interval_seconds)

    async def _publish(self, message: AssessmentOutboxORM) -> None:
        if message.event_type == CANDIDATE_FEEDBACK_EVENT_TYPE:
            await self._publisher.publish_task(
                settings.rabbitmq_settings.send_email_queue_name, await self._candidate_feedback_email(message)
            )
        else:
            # The only other type is employer_notification_requested.v1. Platform Core decides whom to notify.
            request = EmployerNotificationRequested.model_validate(message.payload)
            await self._publisher.publish_event(
                CandidateAssessmentCompleted(
                    event_id=request.event_id,
                    occurred_at=request.occurred_at,
                    correlation_id=request.correlation_id,
                    workspace_id=request.organization_id,
                    payload=CandidateAssessmentCompletedPayload(
                        organization_id=request.organization_id, attempt_id=request.attempt_id
                    ),
                )
            )

    async def _candidate_feedback_email(self, message: AssessmentOutboxORM) -> SendEmailRequested:
        async with self._session_factory() as session:
            uow = self._uow(session)
            async with uow:
                attempt = await uow.assessment_repository.get_attempt(UUID(message.payload["attempt_id"]))
        if attempt is None:
            raise LookupError("attempt_missing")
        return build_candidate_feedback_email(message.event_id, message.payload, attempt.candidate_email_normalized)

    async def dispatch_once(self) -> int:
        async with self._session_factory() as session:
            uow = self._uow(session)
            async with uow:
                messages = await uow.assessment_repository.claim_outbox_messages(limit=20)

        for message in messages:
            try:
                await self._publish(message)
            except Exception as exc:
                async with self._session_factory() as session:
                    uow = self._uow(session)
                    async with uow:
                        await uow.assessment_repository.release_outbox_message(message.id, type(exc).__name__)
                continue
            async with self._session_factory() as session:
                uow = self._uow(session)
                async with uow:
                    await uow.assessment_repository.mark_outbox_published(message.id)
        return len(messages)
