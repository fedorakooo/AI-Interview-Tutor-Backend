from uuid import uuid4

import pytest
from src.infrastructure.mongo.repositories.attempt_data_repository import AttemptDataRepository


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


def stores(attempt_id: str, other_id: str):
    return {
        "events": FakeCollection([{"session_id": attempt_id}, {"session_id": attempt_id}, {"session_id": other_id}]),
        "assessments": FakeCollection([{"attempt_id": attempt_id}, {"attempt_id": other_id}]),
        "reviews": FakeCollection([{"attempt_id": attempt_id}]),
        "feedback": FakeCollection([{"attempt_id": attempt_id}, {"attempt_id": attempt_id}]),
    }


@pytest.mark.asyncio
async def test_eraser_deletes_only_the_records_of_one_attempt() -> None:
    attempt_id, other_id = uuid4(), uuid4()
    collections = stores(str(attempt_id), str(other_id))

    deleted = await AttemptDataRepository(**collections).erase(attempt_id)

    assert deleted == {"events": 2, "assessments": 1, "reviews": 1, "feedback": 2}
    assert collections["events"].documents == [{"session_id": str(other_id)}]
    assert collections["assessments"].documents == [{"attempt_id": str(other_id)}]


@pytest.mark.asyncio
async def test_eraser_is_idempotent() -> None:
    attempt_id = uuid4()
    collections = stores(str(attempt_id), "x")
    eraser = AttemptDataRepository(**collections)

    await eraser.erase(attempt_id)

    assert set((await eraser.erase(attempt_id)).values()) == {0}
