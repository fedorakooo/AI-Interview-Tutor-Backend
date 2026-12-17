import json
from dataclasses import replace

import pytest
from pymongo.errors import DuplicateKeyError, PyMongoError
from src.domain.enums.cv_policy import CvPolicy
from src.domain.events.session_event import SessionEvent
from src.domain.events.session_started import SessionStarted
from src.domain.exceptions.dependency_errors import DependencyUnavailableError
from src.domain.exceptions.session_errors import EventSeqConflictError
from src.infrastructure.mongo.repositories.interview_event_repository import InterviewEventRepository

from tests.fakes.builders import build_context, build_events
from tests.fakes.harness import TEST_CV
from tests.fakes.repositories import InMemoryCompletionOutboxRepository


class FakeCursor:
    def __init__(self, documents: list[dict]) -> None:
        self.documents = documents

    def sort(self, key: str, direction: int) -> "FakeCursor":
        self.documents = sorted(self.documents, key=lambda document: document[key], reverse=direction < 0)
        return self

    async def to_list(self, length: int | None) -> list[dict]:
        return self.documents


class FakeCollection:
    def __init__(self) -> None:
        self.documents: list[dict] = []
        self.indexes: list[tuple] = []

    async def create_index(self, keys, **kwargs) -> None:
        self.indexes.append((keys, kwargs))

    async def insert_one(self, document: dict) -> None:
        if any(d["session_id"] == document["session_id"] and d["seq"] == document["seq"] for d in self.documents):
            raise DuplicateKeyError("duplicate")
        self.documents.append(dict(document))

    def find(self, query: dict, projection: dict) -> FakeCursor:
        hidden = {key for key, value in projection.items() if value == 0}
        matched = [d for d in self.documents if d["session_id"] == query["session_id"]]
        return FakeCursor([{k: v for k, v in d.items() if k not in hidden} for d in matched])


class BrokenCollection:
    async def insert_one(self, document: dict) -> None:
        raise PyMongoError("down")


class FakeSessions:
    def __init__(self) -> None:
        self.epochs: dict[str, int] = {}

    async def find_one_and_update(self, query: dict, update: dict, **kwargs: object) -> dict:
        key = query["_id"]
        self.epochs[key] = self.epochs.get(key, 0) + update["$inc"]["epoch"]
        return {"_id": key, "epoch": self.epochs[key]}

    async def find_one(self, query: dict) -> dict | None:
        epoch = self.epochs.get(query["_id"])
        return None if epoch is None else {"_id": query["_id"], "epoch": epoch}


def build_journal(collection: FakeCollection | BrokenCollection) -> InterviewEventRepository:
    return InterviewEventRepository(collection, FakeSessions(), InMemoryCompletionOutboxRepository())


async def append(journal: InterviewEventRepository, event: SessionEvent) -> None:
    await journal.append_many(event.session_id, await journal.claim_epoch(event.session_id), [event])


async def test_journal_round_trips_events_in_sequence_order() -> None:
    journal = build_journal(FakeCollection())
    events = build_events(CvPolicy.NONE)

    for event in reversed(events):
        await append(journal, event)

    assert await journal.list_events(events[0].session_id) == events


async def test_journal_rejects_a_duplicate_sequence_number() -> None:
    journal = build_journal(FakeCollection())
    event = build_events(CvPolicy.REQUIRED)[0]
    await append(journal, event)

    with pytest.raises(EventSeqConflictError):
        await append(journal, event)


async def test_journal_creates_unique_indexes() -> None:
    collection = FakeCollection()

    await build_journal(collection).ensure_indexes()

    assert all(kwargs == {"unique": True} for _, kwargs in collection.indexes)
    assert len(collection.indexes) == 2


async def test_storage_failure_becomes_a_dependency_error() -> None:
    with pytest.raises(DependencyUnavailableError):
        await append(build_journal(BrokenCollection()), build_events(CvPolicy.REQUIRED)[0])


@pytest.mark.parametrize("kind", ["personal", "corporate", "legacy"])
async def test_journal_returns_the_context_that_the_session_started_with(kind: str) -> None:
    collection = FakeCollection()
    journal = build_journal(collection)
    context = replace(build_context(CvPolicy.REQUIRED, kind, TEST_CV), cv=TEST_CV, cv_reference=None)
    started = build_events(CvPolicy.REQUIRED)[0]
    assert isinstance(started, SessionStarted)
    event = replace(started, session_id=context.session_id, context=context)

    await append(journal, event)

    assert await journal.list_events(context.session_id) == [event]
    [document] = collection.documents
    assert document["attempt_id"] == document["session_id"] == str(context.session_id)
    assert set(document["context"]["cv"]) == {"specialization", "skills", "experience"}
    assert "Alex Candidate" not in json.dumps(document["context"])


async def test_journal_reads_a_start_event_stored_before_the_context_was_added() -> None:
    collection = FakeCollection()
    journal = build_journal(collection)
    event = build_events(CvPolicy.REQUIRED)[0]
    await append(journal, event)
    del collection.documents[0]["context"]

    assert await journal.list_events(event.session_id) == [event]
