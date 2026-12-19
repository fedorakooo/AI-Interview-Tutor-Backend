"""Parallel transactions on a real PostgreSQL. A deadlock would fail a test, because PostgreSQL ends one of them."""

import asyncio
from datetime import UTC, datetime

import pytest

from platform_core.training.adapters.session_repository import SessionRepository
from tests.integration_tests.billing.test_seats import slow
from tests.integration_tests.training.conftest import LATE, Interviews
from tests.integration_tests.training.test_sessions import CHOICE, prepare

repeated = pytest.mark.parametrize("attempt", range(3))


@pytest.fixture(autouse=True)
def slow_reads(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every transaction waits after it reads, so without the locks the others would act on the same old state."""
    for name in ("get_by_key", "get_active_id", "take_overdue"):
        monkeypatch.setattr(SessionRepository, name, slow(getattr(SessionRepository, name)))


@repeated
async def test_parallel_repeats_create_one_session(interviews: Interviews, attempt: int) -> None:
    robin, personal, version = await prepare(interviews)

    responses = await asyncio.gather(*(interviews.start(personal, robin, version, "key", **CHOICE) for _ in range(5)))

    assert sorted(item.status_code for item in responses) == [200, 200, 200, 200, 201]
    assert len({item.json()["id"] for item in responses}) == 1
    assert await interviews.counters(personal) == (0, 1)


@repeated
async def test_parallel_requests_create_one_active_session(interviews: Interviews, attempt: int) -> None:
    robin, personal, version = await prepare(interviews)

    responses = await asyncio.gather(*(interviews.start(personal, robin, version, **CHOICE) for _ in range(5)))

    assert sorted(item.status_code for item in responses) == [201, 409, 409, 409, 409]
    [created] = [item.json()["id"] for item in responses if item.status_code == 201]
    assert {item.json()["active_session_id"] for item in responses if item.status_code == 409} == {created}
    assert await interviews.counters(personal) == (0, 1)


@repeated
async def test_several_instances_expire_every_session_once(interviews: Interviews, attempt: int) -> None:
    owner, _, version = await prepare(interviews, "alice")
    acme = await interviews.organization(owner)
    await interviews.allow_self_training(acme, owner)
    for name in ("robin", "boris", "carol"):
        member = await interviews.join(acme, owner, name)
        await interviews.started(acme, member, version, **CHOICE)
    assert await interviews.counters(acme) == (0, 3)

    interviews.now = datetime.now(UTC) + LATE
    counts = await asyncio.gather(*(interviews.expire() for _ in range(3)))

    # An instance stops when the others hold everything that is left, so only the sum is certain.
    assert sum(counts) == 3
    assert await interviews.counters(acme) == (0, 0)


@repeated
async def test_start_and_expiry_at_once_charge_the_interview(interviews: Interviews, attempt: int) -> None:
    robin, personal, version = await prepare(interviews)
    session_id = await interviews.started(personal, robin, version, **CHOICE)
    started_at = datetime.now(UTC)
    interviews.now = started_at + LATE

    await asyncio.gather(interviews.expire(), interviews.report_start(session_id, started_at))

    assert await interviews.status(session_id) == "in_progress"
    assert await interviews.counters(personal) == (1, 0)
