from uuid import uuid4

import pytest
from src.infrastructure.mongo.repositories.session_data_repository import SessionDataRepository


class FakeCollection:
    def __init__(self, documents: list[dict]) -> None:
        self.documents = documents

    async def delete_many(self, query: dict):
        key, value = next(iter(query.items()))
        before = len(self.documents)
        self.documents[:] = [d for d in self.documents if d.get(key) != value]

        class Result:
            deleted_count = before - len(self.documents)

        return Result()


def stores(session_id: str, other_id: str):
    return {
        "events": FakeCollection([{"session_id": session_id}, {"session_id": session_id}, {"session_id": other_id}]),
        "assessments": FakeCollection([{"attempt_id": session_id}, {"attempt_id": other_id}]),
        "reviews": FakeCollection([{"attempt_id": session_id}]),
        "feedback": FakeCollection([{"attempt_id": session_id}, {"attempt_id": session_id}]),
    }


@pytest.mark.asyncio
async def test_eraser_deletes_only_the_records_of_one_session() -> None:
    session_id, other_id = uuid4(), uuid4()
    collections = stores(str(session_id), str(other_id))

    deleted = await SessionDataRepository(**collections).erase(session_id)

    assert deleted == {"events": 2, "assessments": 1, "reviews": 1, "feedback": 2}
    assert collections["events"].documents == [{"session_id": str(other_id)}]
    assert collections["assessments"].documents == [{"attempt_id": str(other_id)}]


@pytest.mark.asyncio
async def test_eraser_is_idempotent() -> None:
    session_id = uuid4()
    collections = stores(str(session_id), "x")
    eraser = SessionDataRepository(**collections)

    await eraser.erase(session_id)

    assert set((await eraser.erase(session_id)).values()) == {0}
