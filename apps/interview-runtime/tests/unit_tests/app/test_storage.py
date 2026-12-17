from typing import NoReturn

import pytest
from pydantic import ValidationError
from src.app import storage as storage_module
from src.app.storage import create_storage
from src.config import Settings
from src.infrastructure.mongo.repositories import interview_event_repository as mongo_events
from src.infrastructure.postgres.repositories.interview_event_repository import InterviewEventRepository


def forbidden(*args: object, **kwargs: object) -> NoReturn:
    raise AssertionError("The client of the other database must not be created")


async def test_postgres_is_the_default_and_needs_no_mongo_client(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("JOURNAL_BACKEND", raising=False)
    monkeypatch.setattr(storage_module, "AsyncIOMotorClient", forbidden)

    storage = create_storage(Settings())

    assert storage.name == "postgres"
    assert isinstance(storage.events, InterviewEventRepository)
    await storage.close()


async def test_mongo_can_be_selected_for_a_rollback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JOURNAL_BACKEND", "mongo")
    monkeypatch.setattr(storage_module, "create_engine", forbidden)

    storage = create_storage(Settings())

    assert storage.name == "mongodb"
    assert isinstance(storage.events, mongo_events.InterviewEventRepository)
    await storage.close()


def test_unknown_backend_stops_the_start(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JOURNAL_BACKEND", "both")

    with pytest.raises(ValidationError):
        Settings()
