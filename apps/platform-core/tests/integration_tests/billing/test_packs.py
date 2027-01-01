import asyncio
from collections import Counter
from collections.abc import Awaitable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest

from platform_core.billing.adapters.pack_repository import PackRepository
from platform_core.billing.adapters.payment_providers.local import LocalPaymentProvider
from platform_core.billing.adapters.usage_repository import ReservationRepository, UsagePeriodRepository
from platform_core.billing.domain.errors import OperationConflictError, UsageLimitExceededError
from platform_core.billing.domain.payments import DisputeStatus
from platform_core.billing.domain.plans import Plan
from platform_core.billing.domain.reservation import Reservation, ReservationStatus
from tests.integration_tests.billing.conftest import Billing, answer
from tests.integration_tests.billing.payments import Payments, payments, settings
from tests.integration_tests.delays import add_delay

__all__ = ["payments", "settings"]

JANUARY = datetime(2035, 1, 31, 12, tzinfo=UTC)
FEBRUARY = JANUARY.replace(month=2, day=28)

repeated = pytest.mark.parametrize("attempt", range(3))


async def assert_consistent(payments: Payments) -> None:
    async with payments.usage.unit_of_work() as uow:
        assert await uow.ledger.find_mismatches() == []


async def outcomes(*calls: Awaitable[Reservation]) -> Counter[str]:
    async def outcome(call: Awaitable[Reservation]) -> str:
        try:
            return "pack" if (await call).pack_id else "period"
        except UsageLimitExceededError:
            return "refused"

    return Counter(await asyncio.gather(*(outcome(call) for call in calls)))


async def test_a_payment_gives_the_pack_once(billing: Billing, payments: Payments) -> None:
    alice = await billing.person("alice")
    personal = await billing.personal(alice)
    offers = (await payments.request(alice, "GET", personal, "/offers")).json()
    small = {"code": "small", "price": {"amount": 300, "currency": "usd"}, "interviews": 3, "valid_days": 30}
    assert offers["packs"][0] == small

    payment_id = payments.provider.pay_pack(await payments.pack_checkout(personal, alice))
    assert (await billing.entitlements(personal, alice))["packs"] == []
    paid = payments.provider.report_pack(payment_id)
    for webhook in (paid, paid, payments.provider.report_pack(payment_id)):
        assert (await payments.deliver(webhook)).status_code == 204
    found = await billing.entitlements(personal, alice)
    # The pack is shown next to the interviews of the plan and does not change them.
    assert (found["plan"], found["interviews"]["limit"]) == ("trial", 3)
    [pack] = found["packs"]
    lasts = datetime.fromisoformat(pack.pop("expires_at")) - datetime.fromisoformat(pack.pop("purchased_at"))
    assert (pack, lasts) == ({"interviews": 3, "used": 0, "reserved": 0, "left": 3}, timedelta(days=30))


@repeated
async def test_parallel_messages_give_the_pack_once(
    billing: Billing, payments: Payments, monkeypatch: pytest.MonkeyPatch, attempt: int
) -> None:
    alice = await billing.person("alice")
    personal, provider = await billing.personal(alice), payments.provider
    payment_id = provider.pay_pack(await payments.pack_checkout(personal, alice))
    monkeypatch.setattr(PackRepository, "get_by_payment", add_delay(PackRepository.get_by_payment))
    same, others = provider.report_pack(payment_id), [provider.report_pack(payment_id) for _ in range(4)]
    responses = await asyncio.gather(*(payments.deliver(item) for item in [same] * 4 + others))
    assert {item.status_code for item in responses} == {204}
    assert await payments.packs(personal, alice) == [(3, 0, 0, 3)]


async def test_the_period_goes_first_and_then_the_nearest_end(billing: Billing, payments: Payments) -> None:
    alice = await billing.person("alice")
    personal, usage = await billing.personal(alice), payments.usage
    await payments.buy_pack(personal, alice, "large")
    await payments.buy_pack(personal, alice, "small")
    await usage.use(personal, 2)
    # The third interview is the last one of the trial.
    last, first_of_pack = await usage.reserve(personal), await usage.reserve(personal)
    assert (last.pack_id, first_of_pack.pack_id is None) == (None, False)
    assert await usage.counters(personal, alice) == (3, 2, 1)
    assert await payments.packs(personal, alice) == [(3, 0, 1, 2), (10, 0, 0, 10)]
    # The interview returns to the place where it was taken, and the period goes first again.
    await usage.release(last.operation_id)
    await usage.settle(first_of_pack.operation_id)
    assert (await usage.reserve(personal)).pack_id is None
    await usage.use(personal, 3)
    assert await usage.counters(personal, alice) == (3, 2, 1)
    assert await payments.packs(personal, alice) == [(3, 3, 0, 0), (10, 1, 0, 9)]

    refunded = await usage.refund(first_of_pack.operation_id)
    assert (refunded.pack_id, refunded.status) == (first_of_pack.pack_id, ReservationStatus.REFUNDED)
    assert await payments.packs(personal, alice) == [(3, 2, 0, 1), (10, 1, 0, 9)]
    await assert_consistent(payments)
    await billing.identity.query("UPDATE interview_packs SET used = used + 1 WHERE interviews = 3")
    async with usage.unit_of_work() as uow:
        assert [(item.period_id, item.pack_id) for item in await uow.ledger.find_mismatches()] == [
            (None, first_of_pack.pack_id)
        ]


@repeated
async def test_twenty_parallel_requests_at_the_limit(
    billing: Billing, payments: Payments, monkeypatch: pytest.MonkeyPatch, attempt: int
) -> None:
    alice = await billing.person("alice")
    personal, usage = await billing.personal(alice), payments.usage
    await payments.buy_pack(personal, alice)
    await payments.buy_pack(personal, alice)
    await usage.use(personal, 2)
    for repository, name in ((UsagePeriodRepository, "open"), (PackRepository, "find_active")):
        monkeypatch.setattr(repository, name, add_delay(getattr(repository, name)))
    found = await outcomes(*(usage.reserve(personal) for _ in range(20)))
    assert found == {"period": 1, "pack": 6, "refused": 13}
    assert await usage.counters(personal, alice) == (3, 2, 1)
    assert await payments.packs(personal, alice) == [(3, 0, 3, 0)] * 2
    await assert_consistent(payments)


@repeated
async def test_a_refund_in_parallel_with_the_last_interviews(
    billing: Billing, payments: Payments, monkeypatch: pytest.MonkeyPatch, attempt: int
) -> None:
    alice = await billing.person("alice")
    personal, usage = await billing.personal(alice), payments.usage
    payment_id = await payments.buy_pack(personal, alice)
    await usage.use(personal, 3)
    monkeypatch.setattr(PackRepository, "find_active", add_delay(PackRepository.find_active))
    refund = payments.provider.refund_pack(payment_id, 300)
    found, _ = await asyncio.gather(outcomes(*(usage.reserve(personal) for _ in range(6))), payments.send(refund))
    # The interviews that were faster than the refund are the shortfall.
    [row] = await billing.identity.query("SELECT refunded, reserved FROM interview_packs")
    assert (row.refunded, row.reserved, found["period"]) == (3, found["pack"], 0)
    assert await payments.packs(personal, alice) == [(0, 0, found["pack"], 0)]
    assert [item[2]["interviews"] for item in await payments.issues()] == ([found["pack"]] if found["pack"] else [])
    with pytest.raises(UsageLimitExceededError):
        await usage.reserve(personal)


async def test_one_operation_on_the_boundary_of_two_months_is_reserved_once(
    billing: Billing, payments: Payments, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The second transaction already works in the new month, which is empty, and the first one takes a pack."""
    alice = await billing.person("alice")
    acme, usage = await billing.organization(alice, seats=None), payments.usage
    usage.now = JANUARY
    await usage.assign(acme, Plan.TEAM, seats=1)
    await payments.buy_pack(acme, alice, "large")
    await usage.use(acme, 20)
    operation_id, add = uuid4(), ReservationRepository.add

    async def add_after_another(self: ReservationRepository, reservation: Reservation) -> bool:
        if reservation.pack_id:
            monkeypatch.setattr(ReservationRepository, "add", add)
            usage.now = FEBRUARY
            assert (await usage.reserve(acme, operation_id)).pack_id is None
        return await add(self, reservation)

    monkeypatch.setattr(ReservationRepository, "add", add_after_another)
    usage.now = FEBRUARY - timedelta(seconds=1)
    assert (await usage.reserve(acme, operation_id)).pack_id is None
    assert await payments.packs(acme, alice) == [(10, 0, 0, 10)]
    assert [(row.used, row.reserved) for row in await usage.periods(acme)] == [(20, 0), (0, 1)]
    await assert_consistent(payments)


async def test_a_pack_belongs_to_one_workspace(billing: Billing, payments: Payments) -> None:
    owner = await billing.person("alice")
    acme, personal, usage = await billing.organization(owner, seats=2), await billing.personal(owner), payments.usage
    await payments.buy_pack(acme, owner)
    await usage.use(personal, 3)
    with pytest.raises(UsageLimitExceededError):
        await usage.reserve(personal)
    assert (await payments.packs(personal, owner), await payments.packs(acme, owner)) == ([], [(3, 0, 0, 3)])
    # The members of the organization share the pack, but only the owner and the admins pay.
    robin = await billing.join(acme, owner, "robin")
    await usage.use(acme, 41)
    assert await payments.packs(acme, owner) == [(3, 1, 0, 2)]
    assert answer(await payments.request(robin, "POST", acme, "/packs/checkout", json={"code": "small"})) == (
        403,
        "WORKSPACE_ACCESS_DENIED",
    )
    # An operation of the organization cannot be repeated in the personal space.
    held = await usage.reserve(acme)
    with pytest.raises(OperationConflictError):
        await usage.reserve(personal, held.operation_id)


async def test_a_refund_takes_the_rest_and_records_the_shortfall(billing: Billing, payments: Payments) -> None:
    alice = await billing.person("alice")
    personal, usage, provider = await billing.personal(alice), payments.usage, payments.provider
    payment_id = await payments.buy_pack(personal, alice)
    await usage.use(personal, 4)
    held = await usage.reserve(personal)
    # 100 is the price of one interview, and one is still unused.
    await payments.send(provider.refund_pack(payment_id, 100))
    assert (await payments.packs(personal, alice), await payments.issues()) == ([(2, 1, 1, 0)], [])
    await payments.send(provider.refund_pack(payment_id, 100))
    [row] = await billing.identity.query("SELECT id FROM interview_packs")
    record = {"pack_id": str(row.id), "interviews": 1}
    assert await payments.packs(personal, alice) == [(1, 1, 1, 0)]
    assert await payments.issues() == [("pack_refund_shortfall", payment_id, record, True)]
    # The same news again, and the next refund, stay in one record.
    await payments.send(provider.report_pack(payment_id))
    await payments.send(provider.refund_pack(payment_id, 100))
    assert await payments.issues() == [("pack_refund_shortfall", payment_id, {**record, "interviews": 2}, True)]
    with pytest.raises(UsageLimitExceededError):
        await usage.reserve(personal)
    # The interview that was already given can still take place.
    await usage.settle(held.operation_id)
    assert await payments.packs(personal, alice) == [(0, 2, 0, 0)]
    await assert_consistent(payments)

    usage.now += timedelta(days=1)
    other = await payments.buy_pack(personal, alice)
    await payments.send(provider.refund_pack(other, 300))
    await payments.send(provider.refund_pack(other, -300))
    assert await payments.packs(personal, alice) == [(0, 2, 0, 0), (3, 0, 0, 3)]


async def test_a_refund_before_the_news_about_the_payment(billing: Billing, payments: Payments) -> None:
    alice = await billing.person("alice")
    personal, provider = await billing.personal(alice), payments.provider
    payment_id = provider.pay_pack(await payments.pack_checkout(personal, alice))
    paid, refunded = provider.report_pack(payment_id), provider.refund_pack(payment_id, 200)
    for webhook in (refunded, paid):
        await payments.send(webhook)
        assert await payments.packs(personal, alice) == [(1, 0, 0, 1)]
    assert await payments.issues() == []


async def test_packs_need_a_plan_and_end_on_their_date(billing: Billing, payments: Payments) -> None:
    alice = await billing.person("alice")
    acme, personal, usage = await billing.organization(alice, seats=None), await billing.personal(alice), payments.usage

    async def buy(workspace_id: str, code: str) -> tuple[int, str]:
        return answer(await payments.request(alice, "POST", workspace_id, "/packs/checkout", json={"code": code}))

    assert await buy(acme, "small") == (409, "PLAN_REQUIRED")
    assert await buy(personal, "unknown") == (503, "PAYMENTS_UNAVAILABLE")
    await payments.buy_pack(personal, alice)
    await usage.use(personal, 3)
    held = await usage.reserve(personal)
    start = usage.now
    async with usage.unit_of_work() as uow:
        assert await usage.interviews.count_available(UUID(personal), uow) == 2

    await usage.assign(personal, Plan.PRO, end=start + timedelta(days=60))
    usage.now = start + timedelta(days=30)
    assert await payments.packs(personal, alice) == []
    # The interview was taken before the end of the pack, so it is charged there.
    await usage.settle(held.operation_id, started_at=held.expires_at)
    [row] = await billing.identity.query("SELECT used, reserved FROM interview_packs")
    assert tuple(row) == (1, 0)

    await payments.buy_pack(personal, alice, "large")
    usage.now = start + timedelta(days=61)
    async with usage.unit_of_work() as uow:
        assert await usage.interviews.count_available(UUID(personal), uow) == 0
    assert await payments.packs(personal, alice) == [(10, 0, 0, 10)]


async def test_a_pack_of_a_deleted_workspace(billing: Billing, payments: Payments) -> None:
    alice, owner = await billing.person("alice"), await billing.person("boris")
    personal, acme, provider = await billing.personal(alice), await billing.organization(owner), payments.provider
    await payments.buy_pack(personal, alice)
    late = provider.pay_pack(await payments.pack_checkout(acme, owner))
    assert (await alice.request("DELETE", "/user/me/")).status_code == 204
    assert (await owner.request("DELETE", f"/workspaces/{acme}")).status_code == 204
    assert await billing.identity.query("SELECT id FROM interview_packs") == []
    await payments.send(provider.report_pack(late))
    assert await payments.issues() == [("pack_without_workspace", late, {}, True)]
    assert await payments.check.check_packs(provider) == {}


async def test_the_daily_check_compares_the_packs(billing: Billing, payments: Payments) -> None:
    alice = await billing.person("alice")
    personal, provider = await billing.personal(alice), payments.provider
    first, second = [await payments.buy_pack(personal, alice) for _ in range(2)]
    assert await payments.check.check_packs(provider) == {}
    provider.refund_pack(first, 100)
    lost = provider.pay_pack(await payments.pack_checkout(personal, alice))
    del provider.pack_payments[second]
    await payments.check()
    assert {(kind, payment_id): details["fields"] for kind, payment_id, details, _ in await payments.issues()} == {
        ("pack_mismatch", first): ["refunded"],
        ("pack_mismatch", second): ["missing_at_provider"],
        ("pack_mismatch", lost): ["missing_in_core"],
    }
    for payment_id in (first, lost):
        await payments.send(provider.report_pack(payment_id))
    await payments.check()
    assert [item[1] for item in await payments.issues() if item[3]] == [second]


async def test_an_old_difference_stays_open_until_it_is_fixed(billing: Billing, payments: Payments) -> None:
    alice = await billing.person("alice")
    personal, provider = await billing.personal(alice), payments.provider
    lost = provider.pay_pack(await payments.pack_checkout(personal, alice))
    for days in (0, 31, 100):
        payments.usage.now += timedelta(days=days)
        await payments.check()
        assert await payments.issues() == [("pack_mismatch", lost, {"fields": ["missing_in_core"]}, True)]
    await payments.send(provider.report_pack(lost))
    await payments.check()
    assert [item[3] for item in await payments.issues()] == [False]


async def test_a_failure_of_the_provider_gives_no_pack(
    billing: Billing, payments: Payments, monkeypatch: pytest.MonkeyPatch
) -> None:
    alice = await billing.person("alice")
    personal, provider = await billing.personal(alice), payments.provider
    payment_id = provider.pay_pack(await payments.pack_checkout(personal, alice))
    paid = provider.report_pack(payment_id)
    calls, get_pack_payment = 0, LocalPaymentProvider.get_pack_payment

    async def fail_at_the_second_call(self: LocalPaymentProvider, payment_id: str) -> object:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("connection lost")
        return await get_pack_payment(self, payment_id)

    monkeypatch.setattr(LocalPaymentProvider, "get_pack_payment", fail_at_the_second_call)
    with pytest.raises(RuntimeError):
        await payments.send(paid)
    assert await payments.packs(personal, alice) == []
    await payments.send(paid)
    assert await payments.packs(personal, alice) == [(3, 0, 0, 3)]


async def test_a_disputed_pack_cannot_be_used_until_the_dispute_is_won(billing: Billing, payments: Payments) -> None:
    alice = await billing.person("alice")
    personal, provider = await billing.personal(alice), payments.provider
    payment_id = await payments.buy_pack(personal, alice)

    def issue(status: str, *, is_open: bool) -> tuple[str, str, dict[str, Any], bool]:
        details = {"status": status, "payment_id": payment_id, "amount": 300, "paid_for": "pack"}
        return "payment_dispute", f"du_{payment_id}", details, is_open

    # A question of the bank takes no money.
    await payments.send(provider.dispute(payment_id, DisputeStatus.INQUIRY, 300))
    assert (await payments.packs(personal, alice))[0][3] == 3
    await payments.send(provider.dispute(payment_id, DisputeStatus.OPEN, 300))
    assert await payments.packs(personal, alice) == [(0, 0, 0, 0)]
    assert await payments.issues() == [issue("open", is_open=True)]
    assert await payments.check.check_packs(provider) == {}

    # A person has seen it, and the next message about the same state does not open it again.
    await billing.identity.query("UPDATE payment_issues SET resolved_at = now()")
    await payments.send(provider.dispute(payment_id, DisputeStatus.OPEN, 300))
    assert await payments.issues() == [issue("open", is_open=False)]

    payments.usage.now += timedelta(days=1)
    await payments.send(provider.dispute(payment_id, DisputeStatus.LOST, 300))
    assert await payments.packs(personal, alice) == [(0, 0, 0, 0)]
    assert await payments.issues() == [issue("open", is_open=False), issue("lost", is_open=True)]
    await payments.send(provider.dispute(payment_id, DisputeStatus.CLOSED, 300))
    assert await payments.packs(personal, alice) == [(3, 0, 0, 3)]
    assert not any(is_open for _, _, _, is_open in await payments.issues())


async def test_a_dispute_about_used_interviews_is_a_shortfall(billing: Billing, payments: Payments) -> None:
    alice = await billing.person("alice")
    personal, provider = await billing.personal(alice), payments.provider
    payment_id = await payments.buy_pack(personal, alice)
    await billing.identity.query("UPDATE interview_packs SET used = 2")
    await payments.send(provider.dispute(payment_id, DisputeStatus.OPEN, 300))
    issues = {kind: details for kind, _, details, _ in await payments.issues()}
    assert issues["pack_refund_shortfall"]["interviews"] == 2
    assert issues["payment_dispute"]["status"] == "open"


@pytest.mark.parametrize("is_deleted", [False, True])
async def test_a_disputed_plan_is_only_recorded(billing: Billing, payments: Payments, is_deleted: bool) -> None:
    alice = await billing.person("alice")
    personal, provider = await billing.personal(alice), payments.provider
    subscription_id = await payments.buy(personal, alice)
    customer_id = provider.subscriptions[subscription_id].customer_id
    if is_deleted:
        assert (await alice.request("DELETE", "/user/me/")).status_code == 204
    await payments.send(provider.dispute("pi_invoice", DisputeStatus.OPEN, 100, customer_id))
    details = {"status": "open", "payment_id": "pi_invoice", "amount": 100, "paid_for": "plan"}
    assert await payments.issues() == [("payment_dispute", "du_pi_invoice", details, True)]
    [row] = await billing.identity.query("SELECT workspace_id FROM payment_issues")
    assert str(row.workspace_id) == personal
    if not is_deleted:
        assert (await payments.plan(personal, alice))[1]
    # Somebody else's payment on the same account of the provider.
    await payments.send(provider.dispute("pi_other", DisputeStatus.OPEN, 100, "cus_other"))
    assert len(await payments.issues()) == 1
