"""The rules of the interview limit in one transaction after another. The parallel ones are in test_usage_races.py."""

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.exc import DBAPIError

from platform_core.billing.api.errors import BILLING_ERRORS
from platform_core.billing.domain.credits import ModelUsage
from platform_core.billing.domain.errors import (
    OperationConflictError,
    PlanRequiredError,
    ReservationNotFoundError,
    TrialNotActivatedError,
    UsageLimitExceededError,
)
from platform_core.billing.domain.plans import Plan
from platform_core.billing.domain.reservation import ReservationStatus
from platform_core.platform.http.errors import install_error_handlers
from platform_core.workspaces.public import WorkspaceNotFoundError
from tests.integration_tests.billing.conftest import Billing, Usage, answer

# Far from the real time, because the tests also use organizations that start at the real time.
JANUARY = datetime(2035, 1, 31, 12, tzinfo=UTC)
FEBRUARY, MARCH = JANUARY.replace(month=2, day=28), JANUARY.replace(month=3)
MOMENT = timedelta(microseconds=1)


async def test_interview_is_reserved_and_then_charged(billing: Billing, usage: Usage) -> None:
    alice = await billing.person("alice")
    personal = await billing.personal(alice)
    reserved = await usage.reserve(personal)
    assert reserved.status == ReservationStatus.RESERVED
    assert await usage.counters(personal, alice) == (3, 0, 1)
    assert await usage.ledger(personal) == []
    await usage.settle(reserved.operation_id)
    assert await usage.counters(personal, alice) == (3, 1, 0)
    [entry] = await usage.ledger(personal)
    assert tuple(entry) == ("interview_settled", 1, 0, False, reserved.period_id, reserved.operation_id)


async def test_entitlements_show_the_usage_and_the_renewal(billing: Billing, usage: Usage) -> None:
    alice = await billing.person("alice")
    personal = await billing.personal(alice)
    await usage.use(personal)
    await usage.reserve(personal)
    found = await billing.entitlements(personal, alice)
    expected = {"limit": 3, "is_monthly": False, "renews_at": None, "needs_verified_email": False}
    assert found["interviews"] == expected
    assert found["usage"] == {"interviews_used": 1, "interviews_reserved": 1}
    old = (await alice.request("GET", "/billing/entitlements")).json()
    assert (old["limits"], old["usage"]) == ({"interviews_per_month": 3}, {"interviews_per_month": 1})

    assert (await billing.assign(personal, "pro")).status_code == 200
    found = await billing.entitlements(personal, alice)
    start, renewal = (
        datetime.fromisoformat(item) for item in (found["period_start"], found["interviews"]["renews_at"])
    )
    assert timedelta(days=28) <= renewal - start <= timedelta(days=31)
    assert (found["interviews"]["limit"], found["interviews"]["is_monthly"]) == (30, True)
    assert found["usage"] == {"interviews_used": 0, "interviews_reserved": 0}
    # Nothing in the answer tells about the internal cost.
    assert "credit" not in str(found) and "microdollars" not in str(found)


async def test_repeated_operation_returns_the_same_reservation(billing: Billing, usage: Usage) -> None:
    alice, boris = await billing.person("alice"), await billing.person("boris")
    personal, operation_id = await billing.personal(alice), uuid4()
    first = await usage.reserve(personal, operation_id)
    assert await usage.reserve(personal, operation_id) == first
    await usage.settle(operation_id)
    await usage.use(personal, 2)
    # Neither the used limit nor the status stops a repeat.
    repeated = await usage.reserve(personal, operation_id)
    assert (repeated.id, repeated.status) == (first.id, ReservationStatus.SETTLED)
    assert await usage.counters(personal, alice) == (3, 3, 0)
    with pytest.raises(OperationConflictError):
        await usage.reserve(await billing.personal(boris), operation_id)


async def test_failure_of_the_caller_leaves_no_reservation(billing: Billing, usage: Usage) -> None:
    """Step 5.3 stores the session and the audit record in the same transaction."""
    alice = await billing.person("alice")
    personal, operation_id = await billing.personal(alice), uuid4()
    with pytest.raises(RuntimeError, match="session"):
        async with usage.unit_of_work() as uow:
            await usage.interviews.reserve(UUID(personal), operation_id, uow, expires_at=usage.now)
            raise RuntimeError("the session was not stored")
    assert await usage.counters(personal, alice) == (3, 0, 0)
    with pytest.raises(ReservationNotFoundError):
        await usage.settle(operation_id)


async def test_refused_reservation_changes_nothing_even_if_the_caller_commits(billing: Billing, usage: Usage) -> None:
    alice = await billing.person("alice")
    personal = await billing.personal(alice)
    await usage.use(personal, 3)
    async with usage.unit_of_work() as uow:
        with pytest.raises(UsageLimitExceededError):
            await usage.interviews.reserve(UUID(personal), uuid4(), uow, expires_at=usage.now)
    assert await usage.counters(personal, alice) == (3, 3, 0)
    assert len(await billing.identity.query("SELECT id FROM usage_reservations")) == 3


async def test_check_refuses_what_a_reservation_would_refuse(billing: Billing, usage: Usage) -> None:
    async def check(workspace_id: str) -> None:
        async with usage.unit_of_work() as uow:
            await usage.interviews.check_available(UUID(workspace_id), uow)

    alice, boris = await billing.person("alice"), await billing.person("boris", verified=False)
    personal = await billing.personal(alice)
    await check(personal)
    assert await usage.periods(personal) == []
    await usage.use(personal, 2)
    await usage.reserve(personal)
    with pytest.raises(UsageLimitExceededError):
        await check(personal)
    with pytest.raises(TrialNotActivatedError):
        await check(await billing.personal(boris))
    with pytest.raises(PlanRequiredError):
        await check(await billing.organization(alice, seats=None))
    with pytest.raises(WorkspaceNotFoundError):
        await check(str(uuid4()))


async def test_release_and_refund_return_the_interview_once(billing: Billing, usage: Usage) -> None:
    alice = await billing.person("alice")
    personal = await billing.personal(alice)
    released, refunded = await usage.reserve(personal), await usage.reserve(personal)
    for _ in range(2):
        await usage.release(released.operation_id)
    assert await usage.counters(personal, alice) == (3, 0, 1)
    await usage.settle(refunded.operation_id)
    for _ in range(2):
        await usage.refund(refunded.operation_id)
    # A repeated start does not charge a refunded interview again.
    await usage.settle(refunded.operation_id)
    assert await usage.counters(personal, alice) == (3, 0, 0)
    assert [(row.kind, row.interviews) for row in await usage.ledger(personal)] == [
        ("interview_settled", 1),
        ("interview_refunded", -1),
    ]


async def test_start_before_the_deadline_is_charged_once_after_a_release(billing: Billing, usage: Usage) -> None:
    alice = await billing.person("alice")
    personal = await billing.personal(alice)
    in_time, late = await usage.reserve(personal), await usage.reserve(personal)
    for reservation in (in_time, late):
        await usage.release(reservation.operation_id)
    # The free places were taken in the meantime, and the interview still took place.
    await usage.use(personal, 3)
    for _ in range(2):
        await usage.settle(in_time.operation_id, started_at=in_time.expires_at)
        unchanged = await usage.settle(late.operation_id, started_at=late.expires_at + MOMENT)
        assert unchanged.status == ReservationStatus.RELEASED
    assert await usage.counters(personal, alice) == (3, 4, 0)
    with pytest.raises(UsageLimitExceededError):
        await usage.reserve(personal)


async def test_charge_belongs_to_the_period_of_the_reservation(billing: Billing, usage: Usage) -> None:
    alice = await billing.person("alice")
    personal = await billing.personal(alice)
    usage.now = JANUARY
    await usage.assign(personal, Plan.PRO)
    usage.now = FEBRUARY - MOMENT
    reserved = await usage.reserve(personal)
    usage.now = FEBRUARY
    await usage.reserve(personal)
    await usage.settle(reserved.operation_id, started_at=FEBRUARY)
    january, february = (row for row in await usage.periods(personal) if row.plan == "pro")
    assert (january.starts_at, january.ends_at, january.used, january.reserved) == (JANUARY, FEBRUARY, 1, 0)
    assert (february.starts_at, february.ends_at, february.used, february.reserved) == (FEBRUARY, MARCH, 0, 1)


async def test_plan_of_31_january_renews_on_the_last_day_of_february_and_on_31_march(
    billing: Billing, usage: Usage
) -> None:
    alice = await billing.person("alice")
    personal = await billing.personal(alice)
    usage.now = JANUARY
    await usage.assign(personal, Plan.PRO)
    for start, end in ((JANUARY, FEBRUARY), (FEBRUARY, MARCH), (MARCH, JANUARY.replace(month=4, day=30))):
        usage.now = start
        # The rest of the last month is not carried over.
        assert await usage.counters(personal, alice) == (30, 0, 0)
        await usage.use(personal, 2)
        usage.now = end - MOMENT
        assert await usage.counters(personal, alice) == (30, 2, 0)
        assert (await usage.entitlements(personal, alice)).interviews.renews_at == end


async def test_trial_is_given_once_and_does_not_renew(billing: Billing, usage: Usage) -> None:
    alice = await billing.person("alice")
    personal = await billing.personal(alice)
    await usage.use(personal, 3)
    usage.now += timedelta(days=400)
    assert await usage.counters(personal, alice) == (3, 3, 0)
    with pytest.raises(UsageLimitExceededError):
        await usage.reserve(personal)
    # Other dates of the subscription do not give a second trial either.
    await billing.identity.query("UPDATE subscriptions SET period_start = now() + interval '1 day'")
    with pytest.raises(UsageLimitExceededError):
        await usage.reserve(personal)
    with pytest.raises(DBAPIError, match="uq_usage_periods_trial"):
        await billing.identity.query(
            "INSERT INTO usage_periods (id, workspace_id, plan, starts_at, interview_limit)"
            " SELECT gen_random_uuid(), workspace_id, plan, now(), 3 FROM usage_periods"
        )

    await usage.assign(personal, Plan.PRO, end=usage.now + timedelta(days=10))
    await usage.use(personal)
    usage.now += timedelta(days=10)
    # The end of a paid plan does not bring the trial back.
    with pytest.raises(PlanRequiredError):
        await usage.reserve(personal)


async def test_trial_waits_for_a_verified_email(billing: Billing, usage: Usage) -> None:
    alice = await billing.person("alice", verified=False)
    personal = await billing.personal(alice)
    with pytest.raises(TrialNotActivatedError):
        await usage.reserve(personal)
    assert (await billing.entitlements(personal, alice))["interviews"]["needs_verified_email"] is True
    await billing.identity.query("UPDATE users SET is_email_verified = true WHERE id = :id", id=alice.user_id)
    await usage.reserve(personal)
    assert (await billing.entitlements(personal, alice))["interviews"]["needs_verified_email"] is False


async def test_organization_starts_only_with_a_plan(billing: Billing, usage: Usage) -> None:
    alice = await billing.person("alice")
    acme, personal = await billing.organization(alice, seats=None), await billing.personal(alice)
    with pytest.raises(PlanRequiredError):
        await usage.reserve(acme)
    assert (await usage.periods(acme), await usage.periods(personal)) == ([], [])
    await usage.assign(acme, Plan.TEAM, seats=1)
    await usage.reserve(acme)
    assert (await alice.request("DELETE", f"/workspaces/{acme}")).status_code == 204
    for workspace_id in (acme, str(uuid4())):
        with pytest.raises(WorkspaceNotFoundError):
            await usage.reserve(workspace_id)


async def test_used_pool_answers_409_and_keeps_the_personal_limit(billing: Billing, usage: Usage) -> None:
    alice = await billing.person("alice")
    acme, personal = await billing.organization(alice, seats=None), await billing.personal(alice)
    await usage.assign(acme, Plan.TEAM_PILOT)
    await usage.use(acme, 10)

    app = FastAPI()
    install_error_handlers(app, BILLING_ERRORS)

    @app.post("/{workspace_id}")
    async def start(workspace_id: str) -> None:
        """Step 5.3 adds the real route."""
        await usage.reserve(workspace_id)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://core") as client:
        assert answer(await client.post(f"/{acme}")) == (409, "USAGE_LIMIT_EXCEEDED")
        assert await usage.counters(personal, alice) == (3, 0, 0)
        # The same answer comes after the trial.
        await usage.use(personal, 3)
        assert answer(await client.post(f"/{personal}")) == (409, "USAGE_LIMIT_EXCEEDED")


async def test_pool_follows_the_seats_up_at_once_and_down_from_the_next_period(billing: Billing, usage: Usage) -> None:
    alice = await billing.person("alice")
    acme = await billing.organization(alice, seats=None)
    usage.now = JANUARY
    for seats, limit in ((5, 100), (6, 120), (5, 120), (6, 120), (7, 140), (4, 140)):
        await usage.assign(acme, Plan.TEAM, seats=seats, end=JANUARY + timedelta(days=365))
        assert await usage.counters(acme, alice) == (limit, 0, 0), seats
        usage.now += timedelta(days=1)
    usage.now = FEBRUARY
    assert await usage.counters(acme, alice) == (80, 0, 0)


async def test_removed_seat_keeps_the_pool_of_a_period_that_nobody_used(billing: Billing, usage: Usage) -> None:
    alice = await billing.person("alice")
    acme, end = await billing.organization(alice, seats=None), JANUARY + timedelta(days=365)
    usage.now = JANUARY
    await usage.assign(acme, Plan.TEAM, seats=5, end=end)
    # Nothing happens on the boundary itself, so the first change of the new period must see its five seats.
    usage.now = FEBRUARY + timedelta(days=3)
    await usage.assign(acme, Plan.TEAM, seats=4, end=end)
    assert await usage.counters(acme, alice) == (100, 0, 0)
    usage.now = MARCH
    assert await usage.counters(acme, alice) == (80, 0, 0)


async def test_pilot_is_one_period_for_any_number_of_people(billing: Billing, usage: Usage) -> None:
    alice = await billing.person("alice")
    acme = await billing.organization(alice, seats=None)
    usage.now = JANUARY
    await usage.assign(acme, Plan.TEAM_PILOT)
    await usage.use(acme, 4)
    usage.now = JANUARY + timedelta(days=30) - MOMENT
    assert await usage.counters(acme, alice) == (10, 4, 0)
    assert (await usage.entitlements(acme, alice)).interviews.renews_at is None
    usage.now = JANUARY + timedelta(days=30)
    assert await usage.counters(acme, alice) == (0, 0, 0)
    with pytest.raises(PlanRequiredError):
        await usage.reserve(acme)
    assert len(await usage.periods(acme)) == 1


async def add_price(billing: Billing, model: str, since: datetime, input_price: int, output_price: int) -> None:
    await billing.identity.query(
        "INSERT INTO model_prices (provider, model, effective_from, input_price, output_price)"
        " VALUES ('test', :model, :since, :input_price, :output_price)",
        model=model,
        since=since,
        input_price=input_price,
        output_price=output_price,
    )


async def test_cost_of_a_model_uses_the_price_of_its_time(billing: Billing, usage: Usage) -> None:
    alice = await billing.person("alice")
    personal, model = await billing.personal(alice), f"model-{uuid4()}"
    reserved = await usage.reserve(personal)
    await add_price(billing, model, JANUARY, 1_000_000, 2_000_000)
    await add_price(billing, model, FEBRUARY, 3_000_000, 4_000_000)
    calls: list[dict[str, Any]] = [
        {"occurred_at": FEBRUARY - MOMENT},
        {"occurred_at": FEBRUARY},
        {"occurred_at": JANUARY - MOMENT},
        {"occurred_at": FEBRUARY, "model": "unknown"},
        {"occurred_at": FEBRUARY, "input_tokens": None, "output_tokens": None},
        {"occurred_at": FEBRUARY, "operation_id": None},
    ]
    for changes in calls:
        values = {
            "model": model,
            "input_tokens": 10,
            "output_tokens": 5,
            "operation_id": reserved.operation_id,
            **changes,
        }
        call = ModelUsage(usage_id=uuid4(), workspace_id=UUID(personal), provider="test", **values)
        for _ in range(2):
            async with usage.unit_of_work() as uow:
                await usage.interviews.record_model_usage(call, uow)
    rows = await usage.ledger(personal)
    assert [(row.amount_microdollars, row.unpriced) for row in rows] == [
        (20, False),
        (50, False),
        (None, True),
        (None, True),
        (None, True),
        (50, False),
    ]
    assert [row.period_id for row in rows] == [reserved.period_id] * 5 + [None]
    assert await usage.counters(personal, alice) == (3, 0, 1)


async def test_ledger_is_append_only(billing: Billing, usage: Usage) -> None:
    alice = await billing.person("alice")
    personal = await billing.personal(alice)
    await usage.use(personal)
    for statement in ("UPDATE credit_ledger SET interviews = 5", "DELETE FROM credit_ledger", "TRUNCATE credit_ledger"):
        with pytest.raises(DBAPIError, match="append-only"):
            await billing.identity.query(statement)
    # The cost stays after the account, and the rest goes with the workspace.
    assert (await alice.request("DELETE", "/user/me/")).status_code == 204
    assert len(await usage.ledger(personal)) == 1
    assert (
        await billing.identity.query("SELECT id FROM usage_periods UNION ALL SELECT id FROM usage_reservations") == []
    )


async def test_check_finds_counters_that_differ_from_the_ledger(
    billing: Billing, usage: Usage, caplog: pytest.LogCaptureFixture
) -> None:
    alice = await billing.person("alice")
    acme = await billing.organization(alice, seats=None)
    await usage.assign(acme, Plan.TEAM, seats=1)
    await usage.use(acme, 3)
    charged, released, held = [await usage.reserve(acme) for _ in range(3)]
    await usage.settle(charged.operation_id)
    await usage.refund(charged.operation_id)
    await usage.release(released.operation_id)
    await usage.check()
    assert "does not match" not in caplog.text
    assert await usage.counters(acme, alice) == (20, 3, 1)
    for column in ("used", "reserved"):
        await billing.identity.query(f"UPDATE usage_periods SET {column} = {column} + 1")
        async with usage.unit_of_work() as uow:
            assert [item.period_id for item in await uow.ledger.find_mismatches()] == [held.period_id]
        caplog.clear()
        await usage.check()
        assert str(held.period_id) in caplog.text
        await billing.identity.query(f"UPDATE usage_periods SET {column} = {column} - 1")
