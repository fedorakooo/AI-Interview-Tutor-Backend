"""Consume the results of the CV worker for the attempts of the hiring flow."""

import asyncio
import logging
from datetime import timedelta

import aio_pika
from aio_pika import ExchangeType
from aio_pika.abc import AbstractChannel, AbstractQueue
from pydantic import TypeAdapter, ValidationError
from shared_models.messaging import CvAnalysisCompleted, CvAnalysisFailed
from shared_models.messaging.delayed_retry import DelayedRetryPolicy, RejectedMessageError, describe_error
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.application.use_cases.cv.register_cv_result import RegisterCvResultUseCase
from src.config import settings
from src.infrastructure.postgres.repositories.assessment_repository import AssessmentPostgresRepository
from src.infrastructure.postgres.repositories.notification_preference_repository import (
    NotificationPreferencePostgresRepository,
)
from src.infrastructure.postgres.repositories.organization_repository import OrganizationPostgresRepository
from src.infrastructure.postgres.repositories.user_repository import UserPostgresRepository
from src.infrastructure.postgres.repositories.vacancy_repository import VacancyPostgresRepository
from src.infrastructure.postgres.uow import SqlAlchemyUnitOfWork

EVENTS_EXCHANGE = "platform.events"
# The result holds the data of a CV, so no queue keeps it for longer.
RESULT_LIFETIME = timedelta(days=7)
EVENT = TypeAdapter(CvAnalysisCompleted | CvAnalysisFailed)


class CVResultsConsumer:
    """A message that cannot be read goes to the dead-letter queue and does not stop the consumer."""

    def __init__(self, logger: logging.Logger, retry_policy: DelayedRetryPolicy | None = None):
        self.logger = logger
        self._retry_policy = retry_policy or DelayedRetryPolicy(
            settings.rabbitmq_settings.cv_results_queue_name, message_ttl=RESULT_LIFETIME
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

    async def declare(self, channel: AbstractChannel) -> AbstractQueue:
        """Create the queues and subscribe them to the results."""
        exchange = await channel.declare_exchange(EVENTS_EXCHANGE, ExchangeType.TOPIC, durable=True)
        queue = await self._retry_policy.declare(channel)
        for event in (CvAnalysisCompleted, CvAnalysisFailed):
            await queue.bind(exchange, routing_key=event.model_fields["event_type"].default)
        return queue

    async def _run(self) -> None:
        while True:
            try:
                await self._consume_loop()
            except Exception as error:
                self.logger.error("CV results consumer failed: %s", describe_error(error))
            await asyncio.sleep(1)

    async def _consume_loop(self) -> None:
        connection = await aio_pika.connect_robust(settings.rabbitmq_settings.url)
        async with connection:
            channel = await connection.channel(on_return_raises=True)
            await channel.set_qos(prefetch_count=5)
            queue = await self.declare(channel)
            async with queue.iterator() as queue_iter:
                async for message in queue_iter:
                    await self._retry_policy.process(channel, message, self._handle_message)

    async def _handle_message(self, payload: bytes) -> None:
        try:
            event = EVENT.validate_json(payload)
        except ValidationError:
            raise RejectedMessageError("invalid_format") from None
        async with self._session_factory() as session:
            uow = SqlAlchemyUnitOfWork(
                session=session,
                user_repository=UserPostgresRepository(session),
                organization_repository=OrganizationPostgresRepository(session),
                vacancy_repository=VacancyPostgresRepository(session),
                assessment_repository=AssessmentPostgresRepository(session),
                notification_preference_repository=NotificationPreferencePostgresRepository(session),
            )
            registered = await RegisterCvResultUseCase(uow)(event)
        if registered:
            self.logger.info(
                "Registered CV result type=%s correlation_id=%s", event.event_type, event.payload.correlation_id
            )
