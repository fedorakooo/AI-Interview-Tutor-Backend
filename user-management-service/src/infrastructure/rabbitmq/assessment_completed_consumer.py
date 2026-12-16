"""Consume authoritative Interview Service assessment completion events."""

import asyncio
import logging

import aio_pika
from pydantic import ValidationError
from shared_models.assessment.contracts import AssessmentCompleted
from shared_models.messaging.delayed_retry import DelayedRetryPolicy, RejectedMessageError, describe_error
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.application.use_cases.assessments import RegisterAssessmentCompletionUseCase
from src.config import settings
from src.infrastructure.postgres.repositories.assessment_repository import AssessmentPostgresRepository
from src.infrastructure.postgres.repositories.notification_preference_repository import (
    NotificationPreferencePostgresRepository,
)
from src.infrastructure.postgres.repositories.organization_repository import OrganizationPostgresRepository
from src.infrastructure.postgres.repositories.user_cv_upload_repository import UserCVUploadPostgresRepository
from src.infrastructure.postgres.repositories.user_repository import UserPostgresRepository
from src.infrastructure.postgres.repositories.vacancy_repository import VacancyPostgresRepository
from src.infrastructure.postgres.uow import SqlAlchemyUnitOfWork


class AssessmentCompletedConsumer:
    """Durable, idempotent consumer for the one trusted report write-path."""

    def __init__(self, logger: logging.Logger, retry_policy: DelayedRetryPolicy | None = None):
        self.logger = logger
        self._retry_policy = retry_policy or DelayedRetryPolicy(
            settings.rabbitmq_settings.assessment_completed_queue_name
        )
        self._task: asyncio.Task | None = None
        self._engine = create_async_engine(settings.postgres_settings.url)
        self._session_factory = async_sessionmaker(bind=self._engine, expire_on_commit=False)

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
                await self._consume_loop()
            except Exception as error:
                self.logger.error("Assessment completion consumer failed: %s", describe_error(error))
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
            event = AssessmentCompleted.model_validate_json(payload)
        except ValidationError:
            raise RejectedMessageError("invalid_format") from None
        async with self._session_factory() as session:
            uow = SqlAlchemyUnitOfWork(
                session=session,
                user_repository=UserPostgresRepository(session),
                user_cv_upload_repository=UserCVUploadPostgresRepository(session),
                organization_repository=OrganizationPostgresRepository(session),
                vacancy_repository=VacancyPostgresRepository(session),
                assessment_repository=AssessmentPostgresRepository(session),
                notification_preference_repository=NotificationPreferencePostgresRepository(session),
            )
            completed = await RegisterAssessmentCompletionUseCase(uow)(event)
        if completed is None:
            self.logger.info("Ignored duplicate assessment completion event_id=%s", event.event_id)
        else:
            self.logger.info("Registered assessment completion attempt_id=%s", event.attempt_id)
