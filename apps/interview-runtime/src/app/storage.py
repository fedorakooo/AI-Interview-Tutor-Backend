from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from motor.motor_asyncio import AsyncIOMotorClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from src.config import MongoSettings, Settings
from src.domain.interfaces.repositories.assessment_repository import IAssessmentRepository
from src.domain.interfaces.repositories.completion_outbox_repository import ICompletionOutboxRepository
from src.domain.interfaces.repositories.feedback_repository import IFeedbackRepository
from src.domain.interfaces.repositories.interview_event_repository import IInterviewEventRepository
from src.domain.interfaces.repositories.session_data_repository import ISessionDataRepository
from src.infrastructure.mappers.outbox_message_row_mapper import OutboxMessageRowMapper
from src.infrastructure.mongo.repositories import assessment_repository as mongo_assessments
from src.infrastructure.mongo.repositories import completion_outbox_repository as mongo_completion_outbox
from src.infrastructure.mongo.repositories import feedback_repository as mongo_feedback
from src.infrastructure.mongo.repositories import interview_event_repository as mongo_events
from src.infrastructure.mongo.repositories import session_data_repository as mongo_session_data
from src.infrastructure.postgres.engine import create_engine
from src.infrastructure.postgres.repositories.assessment_repository import AssessmentRepository
from src.infrastructure.postgres.repositories.completion_outbox_repository import CompletionOutboxRepository
from src.infrastructure.postgres.repositories.feedback_repository import FeedbackRepository
from src.infrastructure.postgres.repositories.interview_event_repository import InterviewEventRepository
from src.infrastructure.postgres.repositories.session_data_repository import SessionDataRepository


async def _nothing() -> None:
    return None


@dataclass(frozen=True)
class Storage:
    # The name of the database in the answer of the readiness check.
    name: str
    events: IInterviewEventRepository
    assessments: IAssessmentRepository
    feedback: IFeedbackRepository
    completion_outbox: ICompletionOutboxRepository
    session_data: ISessionDataRepository
    prepare: Callable[[], Awaitable[None]] = _nothing
    ping: Callable[[], Awaitable[None]] = _nothing
    close: Callable[[], Awaitable[None]] = _nothing


def create_storage(settings: Settings) -> Storage:
    if settings.journal_backend == "mongo":
        return mongo_storage(AsyncIOMotorClient(settings.mongo_settings.url), settings.mongo_settings)
    return postgres_storage(
        create_engine(settings.postgres_settings), settings.rabbitmq_settings.assessment_completed_queue_name
    )


def postgres_storage(engine: AsyncEngine, completed_queue_name: str) -> Storage:
    message_mapper = OutboxMessageRowMapper(completed_queue_name)

    async def ping() -> None:
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))

    return Storage(
        name="postgres",
        events=InterviewEventRepository(engine, message_mapper),
        assessments=AssessmentRepository(engine),
        feedback=FeedbackRepository(engine),
        completion_outbox=CompletionOutboxRepository(engine, message_mapper),
        session_data=SessionDataRepository(engine),
        ping=ping,
        close=engine.dispose,
    )


def mongo_storage(client: AsyncIOMotorClient, settings: MongoSettings) -> Storage:
    database = client[settings.db_name]
    event_collection = database[settings.interview_events_collection_name]
    assessment_collection = database[settings.interview_assessments_collection_name]
    review_collection = database[settings.interview_assessment_reviews_collection_name]
    feedback_collection = database[settings.interview_feedback_collection_name]

    assessments = mongo_assessments.AssessmentRepository(assessment_collection, review_collection)
    feedback = mongo_feedback.FeedbackRepository(feedback_collection)
    completion_outbox = mongo_completion_outbox.CompletionOutboxRepository(
        database[settings.interview_completion_outbox_collection_name]
    )
    events = mongo_events.InterviewEventRepository(
        event_collection, database[settings.interview_sessions_collection_name], completion_outbox
    )

    async def prepare() -> None:
        for repository in (events, assessments, feedback, completion_outbox):
            await repository.ensure_indexes()

    async def ping() -> None:
        await client.admin.command("ping")

    async def close() -> None:
        client.close()

    return Storage(
        name="mongodb",
        events=events,
        assessments=assessments,
        feedback=feedback,
        completion_outbox=completion_outbox,
        session_data=mongo_session_data.SessionDataRepository(
            events=event_collection,
            assessments=assessment_collection,
            reviews=review_collection,
            feedback=feedback_collection,
        ),
        prepare=prepare,
        ping=ping,
        close=close,
    )
