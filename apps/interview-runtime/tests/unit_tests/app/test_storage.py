from src.app.storage import create_storage
from src.config import Settings
from src.infrastructure.postgres.repositories.interview_event_repository import InterviewEventRepository


async def test_interviews_are_stored_in_postgres() -> None:
    storage = create_storage(Settings())

    assert isinstance(storage.events, InterviewEventRepository)
    await storage.close()
