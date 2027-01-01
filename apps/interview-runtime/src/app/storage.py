from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from src.config import Settings
from src.domain.interfaces.repositories.event_outbox_repository import IEventOutboxRepository
from src.domain.interfaces.repositories.interview_event_repository import IInterviewEventRepository
from src.domain.interfaces.repositories.session_activity_repository import ISessionActivityRepository
from src.domain.interfaces.repositories.session_data_repository import ISessionDataRepository
from src.infrastructure.postgres.engine import create_engine
from src.infrastructure.postgres.repositories.event_outbox_repository import EventOutboxRepository
from src.infrastructure.postgres.repositories.interview_event_repository import InterviewEventRepository
from src.infrastructure.postgres.repositories.session_activity_repository import SessionActivityRepository
from src.infrastructure.postgres.repositories.session_data_repository import SessionDataRepository


async def _do_nothing() -> None:
    return None


@dataclass(frozen=True)
class Storage:
    events: IInterviewEventRepository
    activity: ISessionActivityRepository
    event_outbox: IEventOutboxRepository
    session_data: ISessionDataRepository
    ping: Callable[[], Awaitable[None]] = _do_nothing
    close: Callable[[], Awaitable[None]] = _do_nothing


def create_storage(settings: Settings) -> Storage:
    return create_postgres_storage(create_engine(settings.postgres_settings))


def create_postgres_storage(engine: AsyncEngine) -> Storage:
    async def ping() -> None:
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))

    return Storage(
        events=InterviewEventRepository(engine),
        activity=SessionActivityRepository(engine),
        event_outbox=EventOutboxRepository(engine),
        session_data=SessionDataRepository(engine),
        ping=ping,
        close=engine.dispose,
    )
