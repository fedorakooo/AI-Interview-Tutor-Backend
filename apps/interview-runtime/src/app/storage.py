from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from src.config import Settings
from src.domain.interfaces.repositories.assessment_repository import IAssessmentRepository
from src.domain.interfaces.repositories.completion_outbox_repository import ICompletionOutboxRepository
from src.domain.interfaces.repositories.event_outbox_repository import IEventOutboxRepository
from src.domain.interfaces.repositories.feedback_repository import IFeedbackRepository
from src.domain.interfaces.repositories.interview_event_repository import IInterviewEventRepository
from src.domain.interfaces.repositories.session_activity_repository import ISessionActivityRepository
from src.domain.interfaces.repositories.session_data_repository import ISessionDataRepository
from src.infrastructure.mappers.outbox_message_row_mapper import OutboxMessageRowMapper
from src.infrastructure.postgres.engine import create_engine
from src.infrastructure.postgres.repositories.assessment_repository import AssessmentRepository
from src.infrastructure.postgres.repositories.completion_outbox_repository import CompletionOutboxRepository
from src.infrastructure.postgres.repositories.event_outbox_repository import EventOutboxRepository
from src.infrastructure.postgres.repositories.feedback_repository import FeedbackRepository
from src.infrastructure.postgres.repositories.interview_event_repository import InterviewEventRepository
from src.infrastructure.postgres.repositories.session_activity_repository import SessionActivityRepository
from src.infrastructure.postgres.repositories.session_data_repository import SessionDataRepository


async def _nothing() -> None:
    return None


@dataclass(frozen=True)
class Storage:
    events: IInterviewEventRepository
    activity: ISessionActivityRepository
    event_outbox: IEventOutboxRepository
    assessments: IAssessmentRepository
    feedback: IFeedbackRepository
    completion_outbox: ICompletionOutboxRepository
    session_data: ISessionDataRepository
    ping: Callable[[], Awaitable[None]] = _nothing
    close: Callable[[], Awaitable[None]] = _nothing


def create_storage(settings: Settings) -> Storage:
    return postgres_storage(
        create_engine(settings.postgres_settings), settings.rabbitmq_settings.assessment_completed_queue_name
    )


def postgres_storage(engine: AsyncEngine, completed_queue_name: str) -> Storage:
    message_mapper = OutboxMessageRowMapper(completed_queue_name)

    async def ping() -> None:
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))

    return Storage(
        events=InterviewEventRepository(engine, message_mapper),
        activity=SessionActivityRepository(engine),
        event_outbox=EventOutboxRepository(engine, message_mapper),
        assessments=AssessmentRepository(engine),
        feedback=FeedbackRepository(engine),
        completion_outbox=CompletionOutboxRepository(engine),
        session_data=SessionDataRepository(engine),
        ping=ping,
        close=engine.dispose,
    )
