import socket
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI

from src.api.dependencies.database import get_async_engine
from src.api.dependencies.s3 import get_s3_client
from src.config import settings
from src.infrastructure.jobs.assessment_retention_job import AssessmentRetentionJob
from src.infrastructure.logger.logger import logger
from src.infrastructure.rabbitmq.assessment_completed_consumer import AssessmentCompletedConsumer
from src.infrastructure.rabbitmq.assessment_outbox_dispatcher import AssessmentOutboxDispatcher
from src.infrastructure.rabbitmq.cv_results_consumer import CVResultsConsumer
from src.infrastructure.rabbitmq.user_deleted_consumer import UserDeletedConsumer


def wait_for_rabbitmq(
    host: str = settings.rabbitmq_settings.host,
    port: int = settings.rabbitmq_settings.port,
    timeout: float = settings.rabbitmq_settings.timeout,
) -> None:
    start = time.time()
    while time.time() - start < timeout:
        try:
            with socket.create_connection((host, port), timeout=1.0):
                logger.info("RabbitMQ connection established")
                return
        except Exception:
            time.sleep(1.0)
            logger.info("Waiting for RabbitMQ connection")

    raise TimeoutError("RabbitMQ connection timed out")


@asynccontextmanager
async def lifespan(app: FastAPI):
    async_engine = get_async_engine()
    wait_for_rabbitmq()
    cv_results_consumer = CVResultsConsumer(logger=logger)
    assessment_completed_consumer = AssessmentCompletedConsumer(logger=logger)
    assessment_outbox_dispatcher = AssessmentOutboxDispatcher(logger=logger)
    user_deleted_consumer = UserDeletedConsumer(logger=logger, s3_client=get_s3_client())
    await cv_results_consumer.start()
    await user_deleted_consumer.start()
    await assessment_completed_consumer.start()
    await assessment_outbox_dispatcher.start()
    assessment_retention_job = AssessmentRetentionJob(logger=logger)
    await assessment_retention_job.start()

    try:
        yield
    finally:
        await cv_results_consumer.stop()
        await user_deleted_consumer.stop()
        await assessment_completed_consumer.stop()
        await assessment_outbox_dispatcher.stop()
        await assessment_retention_job.stop()
        if async_engine:
            await async_engine.dispose()
