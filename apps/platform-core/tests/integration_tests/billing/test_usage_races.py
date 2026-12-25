"""Parallel transactions on a real PostgreSQL. A deadlock would fail a test, because PostgreSQL ends one of them."""

import asyncio
from collections import Counter
from collections.abc import Awaitable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import httpx
import pytest

from platform_core.billing.adapters.usage_repository import ReservationRepository, UsagePeriodRepository
from platform_core.billing.domain.errors import ReservationNotFoundError, UsageLimitExceededError
from platform_core.billing.domain.plans import Plan
from platform_core.billing.domain.reservation import Reservation
from platform_core.workspaces.public import WorkspaceNotFoundError
from tests.integration_tests.billing.conftest import Billing, Usage
from tests.integration_tests.billing.test_seats import slow

# Far from the real time, because the tests also use organizations that start at the real time.
JANUARY = datetime(2035, 1, 31, 12, tzinfo=UTC)
FEBRUARY = JANUARY.replace(month=2, day=28)

repeated = pytest.mark.parametrize("attempt", range(3))


@pytest.fixture(autouse=True)
def slow_reads(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every transaction waits after it reads, so without the locks the others would act on the same old state."""
    reads: list[tuple[type[Any], str]] = [(ReservationRepository, "get"), (UsagePeriodRepository, "open")]
    for repository, name in reads:
        monkeypatch.setattr(repository, name, slow(getattr(repository, name)))


async def outcomes(*calls: Awaitable[Reservation]) -> Counter[str]:
    """Count the results. An unexpected error, such as a deadlock, fails the test."""

    async def outcome(call: Awaitable[Reservation]) -> str:
        try:
            return (await call).status
        except UsageLimitExceededError:
            return "refused"

    return Counter(await asyncio.gather(*(outcome(call) for call in calls)))


@repeated
async def test_one_of_twenty_parallel_requests_takes_the_last_interview(
    billing: Billing, usage: Usage, attempt: int
) -> None:
    alice = await billing.person("alice")
    personal = await billing.personal(alice)
    await usage.use(personal, 2)
    assert await outcomes(*(usage.reserve(personal) for _ in range(20))) == {"reserved": 1, "refused": 19}
    assert await usage.counters(personal, alice) == (3, 2, 1)


@repeated
async def test_ten_repeats_of_one_operation_reserve_and_charge_once(
    billing: Billing, usage: Usage, attempt: int
) -> None:
    alice = await billing.person("alice")
    personal, operation_id = await billing.personal(alice), uuid4()
    reservations = await asyncio.gather(*(usage.reserve(personal, operation_id) for _ in range(10)))
    assert len({item.id for item in reservations}) == 1
    assert await usage.counters(personal, alice) == (3, 0, 1)
    await asyncio.gather(*(usage.settle(operation_id) for _ in range(10)))
    assert await usage.counters(personal, alice) == (3, 1, 0)
    assert [(row.kind, row.interviews) for row in await usage.ledger(personal)] == [("interview_settled", 1)]
    await asyncio.gather(*(usage.refund(operation_id) for _ in range(10)))
    assert await usage.counters(personal, alice) == (3, 0, 0)
    assert len(await usage.ledger(personal)) == 2


@repeated
async def test_parallel_requests_create_every_period_once(billing: Billing, usage: Usage, attempt: int) -> None:
    alice = await billing.person("alice")
    personal = await billing.personal(alice)
    # The trial appears with its first interviews, and the months of Pro on both sides of a boundary.
    assert await outcomes(*(usage.reserve(personal) for _ in range(10))) == {"reserved": 3, "refused": 7}
    usage.now = JANUARY
    await usage.assign(personal, Plan.PRO)
    for usage.now in (FEBRUARY, FEBRUARY + timedelta(days=40)):
        assert await outcomes(*(usage.reserve(personal) for _ in range(10))) == {"reserved": 10}
    found = sorted((row.plan, row.interview_limit, row.reserved) for row in await usage.periods(personal))
    assert found == [("pro", 30, 0), ("pro", 30, 10), ("pro", 30, 10), ("trial", 3, 3)]


@repeated
async def test_one_operation_on_both_sides_of_a_boundary_reserves_once(
    billing: Billing, usage: Usage, attempt: int
) -> None:
    alice = await billing.person("alice")
    personal, operation_id = await billing.personal(alice), uuid4()
    usage.now = JANUARY
    await usage.assign(personal, Plan.PRO)
    later = Usage(billing, usage.session_factory, usage.limits, now=FEBRUARY)
    first, second = await asyncio.gather(usage.reserve(personal, operation_id), later.reserve(personal, operation_id))
    assert first.id == second.id
    assert sum(row.reserved for row in await usage.periods(personal)) == 1


@repeated
async def test_parallel_messages_about_one_interview_agree(billing: Billing, usage: Usage, attempt: int) -> None:
    alice = await billing.person("alice")
    personal = await billing.personal(alice)
    started, failed = await usage.reserve(personal), await usage.reserve(personal)
    await asyncio.gather(
        *(usage.release(item.operation_id) for item in (started, failed) for _ in range(2)),
        *(usage.settle(item.operation_id) for item in (started, failed) for _ in range(2)),
        *(usage.refund(failed.operation_id) for _ in range(2)),
    )
    assert await usage.counters(personal, alice) == (3, 1, 0)
    async with usage.unit_of_work() as uow:
        assert await uow.ledger.find_mismatches() == []


@repeated
async def test_parallel_charges_over_a_threshold_send_one_email(billing: Billing, usage: Usage, attempt: int) -> None:
    owner = await billing.person("alice")
    acme = await billing.organization(owner)
    await billing.join(acme, owner, "boris", "admin")
    await billing.join(acme, owner, "robin")
    reservations = [await usage.reserve(acme) for _ in range(20)]
    await billing.identity.query("UPDATE usage_periods SET interview_limit = 20")
    for item in reservations[:15]:
        await usage.settle(item.operation_id)
    assert await usage.emails("interview_pool_used") == []
    await asyncio.gather(*(usage.settle(item.operation_id) for item in reservations[15:19]))
    managers = ("alice@example.com", "boris@example.com")
    assert await usage.emails("interview_pool_used") == [(address, "80") for address in managers]

    # After the refunds the usage goes over the first threshold again.
    for item in reservations[:4]:
        await usage.refund(item.operation_id)
    await asyncio.gather(*(usage.use(acme) for _ in range(4)), usage.settle(reservations[19].operation_id))
    expected = sorted((address, percent) for address in managers for percent in ("100", "80"))
    assert await usage.emails("interview_pool_used") == expected


@repeated
async def test_changes_of_the_plan_the_seats_and_the_usage_do_not_block_each_other(
    billing: Billing, usage: Usage, attempt: int
) -> None:
    owner = await billing.person("alice")
    acme = await billing.organization(owner, seats=None)
    await usage.assign(acme, Plan.TEAM, seats=5)
    held = [await usage.reserve(acme) for _ in range(6)]
    end = usage.now + timedelta(days=365)
    results = await asyncio.gather(
        *(usage.reserve(acme) for _ in range(6)),
        *(usage.settle(item.operation_id) for item in held[:3]),
        *(usage.release(item.operation_id) for item in held[3:]),
        *(usage.assign(acme, Plan.TEAM, seats=seats, end=end) for seats in (6, 5, 7)),
        *(billing.try_invite(acme, owner, f"guest{number}") for number in range(2)),
        return_exceptions=True,
    )
    assert [item for item in results if isinstance(item, BaseException)] == []
    assert await usage.counters(acme, owner) == (140, 3, 6)


@repeated
async def test_account_deletion_waits_for_the_usage(billing: Billing, usage: Usage, attempt: int) -> None:
    alice = await billing.person("alice")
    personal = await billing.personal(alice)
    reserved = await usage.reserve(personal)
    results: tuple[httpx.Response | BaseException, Reservation | BaseException, Reservation | BaseException]
    results = await asyncio.gather(
        alice.request("DELETE", "/user/me/"),
        usage.settle(reserved.operation_id),
        usage.reserve(personal),
        return_exceptions=True,
    )
    deleted, settled, reserved_again = results
    assert not isinstance(deleted, BaseException) and deleted.status_code == 204
    # The other two either finish before the deletion or find nothing.
    errors = [item for item in (settled, reserved_again) if isinstance(item, BaseException)]
    assert all(isinstance(item, ReservationNotFoundError | WorkspaceNotFoundError) for item in errors), errors
    assert await usage.periods(personal) == []
