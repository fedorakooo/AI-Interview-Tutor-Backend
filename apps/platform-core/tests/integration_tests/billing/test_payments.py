import asyncio
import logging
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest

from platform_core.billing.adapters.payment_providers.local import LocalPaymentProvider, Webhook
from platform_core.billing.adapters.payment_repository import PaymentRepository
from platform_core.billing.domain.errors import InvalidWebhookError, PaymentProviderError
from platform_core.billing.domain.payments import PaymentStatus
from platform_core.billing.domain.plans import Plan
from platform_core.config import PaymentSettings, Settings
from platform_core.main import create_app
from platform_core.workspaces.repository import WorkspaceRepository
from tests.integration_tests.billing.conftest import NEXT_YEAR, Billing, answer
from tests.integration_tests.billing.payments import Payments, payments, settings
from tests.integration_tests.delays import add_delay

__all__ = ["payments", "settings"]

JANUARY = datetime(2035, 1, 31, 12, tzinfo=UTC)
FEBRUARY = JANUARY.replace(month=2, day=28)
MARCH = JANUARY.replace(month=3)

repeated = pytest.mark.parametrize("attempt", range(3))


async def test_a_payment_starts_the_plan_and_the_return_page_does_not(billing: Billing, payments: Payments) -> None:
    alice = await billing.person("alice")
    personal = await billing.personal(alice)
    offers = (await payments.request(alice, "GET", personal, "/offers")).json()
    assert offers["plans"] == [
        {
            "plan": "pro",
            "price": {"amount": 100, "currency": "usd"},
            "interviews_per_month": 30,
            "is_per_seat": False,
        }
    ]
    response = await payments.request(
        alice, "POST", personal, "/checkout", json={"plan": "pro", "success_url": "https://evil.example.com"}
    )
    assert response.status_code == 201
    url = response.json()["url"]
    assert url.startswith(f"http://localhost:3000/workspace-plan?workspace_id={personal}&checkout=")

    paid = payments.provider.pay_checkout(url.split("&checkout=")[1])
    before = await billing.entitlements(personal, alice)
    assert (before["plan"], before["payment"], before["interviews"]["limit"]) == ("trial", None, 3)

    assert (await payments.deliver(paid)).status_code == 204
    after = await billing.entitlements(personal, alice)
    assert (after["plan"], after["status"], after["interviews"]["limit"]) == ("pro", "active", 30)
    assert (after["payment"]["status"], after["payment"]["cancels_at"], after["payment"]["grace_until"]) == (
        "active",
        None,
        None,
    )
    assert after["payment"]["paid_until"] == after["interviews"]["renews_at"]
    [record] = [row for row in await billing.audit(personal) if row.action == "billing.plan_paid"]
    assert (record.actor_user_id, record.details["to"]["plan"]) == (alice.user_id, "pro")


async def test_a_message_with_a_bad_signature_changes_nothing(billing: Billing, payments: Payments) -> None:
    alice = await billing.person("alice")
    personal = await billing.personal(alice)
    paid = payments.provider.pay_checkout(await payments.checkout(personal, alice))
    header = paid.headers["stripe-signature"]
    for forged in (
        Webhook(paid.body, {}),
        Webhook(paid.body, {"stripe-signature": header[:-1] + ("0" if header[-1] != "0" else "1")}),
        Webhook(paid.body.replace(b"evt_", b"evt-"), paid.headers),
    ):
        assert answer(await payments.deliver(forged)) == (400, "WEBHOOK_INVALID")
    payments.usage.now += timedelta(minutes=6)
    with pytest.raises(InvalidWebhookError):
        await payments.send(paid)
    assert (await billing.entitlements(personal, alice))["plan"] == "trial"
    assert await billing.identity.query("SELECT id FROM payment_events") == []


async def test_repeated_and_reversed_messages_give_the_current_state(billing: Billing, payments: Payments) -> None:
    alice = await billing.person("alice")
    personal = await billing.personal(alice)
    provider = payments.provider
    payments.usage.now += timedelta(hours=1)
    started = provider.pay_checkout(await payments.checkout(personal, alice))
    subscription_id = next(iter(provider.subscriptions))
    failed = provider.fail_renewal(subscription_id)
    renewed = provider.renew(subscription_id)
    payments.usage.now += timedelta(minutes=1)
    ended = provider.end(subscription_id)
    # The last message comes first, and it already shows the end.
    for webhook in (ended, renewed, failed, started, ended, started):
        await payments.send(webhook)
        assert await payments.plan(personal, alice) == (Plan.PRO, False, 1)
    assert len(await billing.identity.query("SELECT id FROM payment_events")) == 4
    assert [row.status for row in await payments.paid_rows(personal)] == ["ended"]
    changes = [row for row in await billing.audit(personal) if row.action == "billing.plan_paid"]
    assert len(changes) == 4


@repeated
async def test_one_message_in_parallel_is_processed_once(
    billing: Billing, payments: Payments, monkeypatch: pytest.MonkeyPatch, attempt: int
) -> None:
    alice = await billing.person("alice")
    personal = await billing.personal(alice)
    paid = payments.provider.pay_checkout(await payments.checkout(personal, alice))
    monkeypatch.setattr(PaymentRepository, "add_event", add_delay(PaymentRepository.add_event))
    responses = await asyncio.gather(*(payments.deliver(paid) for _ in range(8)))
    assert {item.status_code for item in responses} == {204}
    assert len([row for row in await billing.audit(personal) if row.action == "billing.plan_paid"]) == 1


@repeated
async def test_parallel_messages_end_in_the_last_state(
    billing: Billing, payments: Payments, monkeypatch: pytest.MonkeyPatch, attempt: int
) -> None:
    """A slow transaction with an old state must not overwrite the result of a faster one."""
    owner = await billing.person("alice")
    acme = await billing.organization(owner, seats=None)
    provider = payments.provider
    subscription_id = await payments.buy(acme, owner, "team", 3)
    monkeypatch.setattr(LocalPaymentProvider, "get_subscription", add_delay(LocalPaymentProvider.get_subscription))

    async def change(seats: int) -> None:
        await asyncio.sleep(0.02 * seats)
        await provider.change_seats(subscription_id, seats, charge=True)
        await payments.send(provider.report(subscription_id))

    await asyncio.gather(*(change(seats) for seats in (4, 5, 6, 7)))
    assert await payments.plan(acme, owner) == (Plan.TEAM, True, 7)
    assert (await payments.usage.counters(acme, owner))[0] == 140


async def test_a_failure_during_the_message_leaves_it_for_the_next_attempt(
    billing: Billing, payments: Payments, monkeypatch: pytest.MonkeyPatch
) -> None:
    alice = await billing.person("alice")
    personal = await billing.personal(alice)
    paid = payments.provider.pay_checkout(await payments.checkout(personal, alice))

    async def fail(self: LocalPaymentProvider, subscription_id: str) -> None:
        raise PaymentProviderError()

    with monkeypatch.context() as patch:
        patch.setattr(LocalPaymentProvider, "get_subscription", fail)
        assert answer(await payments.deliver(paid)) == (502, "PAYMENT_PROVIDER_ERROR")
    assert (await payments.deliver(paid)).status_code == 204
    assert (await billing.entitlements(personal, alice))["plan"] == "pro"


async def test_only_the_owner_and_the_admins_manage_the_payments(billing: Billing, payments: Payments) -> None:
    owner = await billing.person("alice")
    acme = await billing.organization(owner)
    admin, member = await billing.join(acme, owner, "boris", "admin"), await billing.join(acme, owner, "robin")
    stranger = await billing.person("denis")
    await billing.end_plan(acme)
    calls: list[tuple[str, str, dict[str, Any] | None]] = [
        ("GET", "/offers", None),
        ("POST", "/checkout", {"plan": "team", "seats": 5}),
        ("POST", "/packs/checkout", {"code": "small"}),
        ("PUT", "/seats", {"seats": 6}),
        ("DELETE", "/seats/pending", None),
        ("PUT", "/cancellation", None),
        ("DELETE", "/cancellation", None),
        ("POST", "/portal", None),
    ]
    for person, status in ((member, 403), (stranger, 404)):
        for method, path, body in calls:
            response = await payments.request(person, method, acme, path, json=body)
            assert response.status_code == status, (path, response.text)
    assert payments.provider.checkouts == payments.provider.pack_checkouts == {}

    await payments.buy(acme, admin, "team", 5)
    for person in (admin, owner):
        for method, path, body in calls[2:]:
            response = await payments.request(person, method, acme, path, json=body)
            assert response.status_code in (201, 202), (path, response.text)
    assert (await billing.identity.client.post(f"/api/v1/workspaces/{acme}/billing/portal")).status_code == 401


async def test_a_failed_renewal_has_seven_days_and_keeps_the_data(billing: Billing, payments: Payments) -> None:
    owner = await billing.person("alice")
    acme, usage = await billing.organization(owner, seats=None), payments.usage
    usage.now = JANUARY
    subscription_id = await payments.buy(acme, owner, "team", 5)
    await usage.use(acme, 2)

    # The month has ended, and the message about the renewal is late.
    usage.now = FEBRUARY + timedelta(minutes=1)
    assert await payments.plan(acme, owner) == (Plan.TEAM, True, 5)
    usage.now = FEBRUARY + timedelta(hours=1)
    await payments.send(payments.provider.fail_renewal(subscription_id))
    failed_at = usage.now
    found = await usage.entitlements(acme, owner)
    assert found.paid_subscription is not None
    assert (found.paid_subscription.status, found.paid_subscription.grace_until) == (
        PaymentStatus.PAST_DUE,
        failed_at + timedelta(days=7),
    )
    await usage.notify_about_plan_ends()
    assert await usage.emails("plan_expiring") == [("alice@example.com", "7 March 2035")]

    # The next attempts of the bank do not move the end.
    usage.now = failed_at + timedelta(days=5)
    await payments.send(payments.provider.fail_renewal(subscription_id))
    usage.now = failed_at + timedelta(days=7, seconds=-1)
    assert (await payments.plan(acme, owner))[1]
    usage.now = failed_at + timedelta(days=7)
    assert not (await payments.plan(acme, owner))[1]
    assert await usage.counters(acme, owner) == (0, 0, 0)
    assert sum(row.used for row in await usage.periods(acme)) == 2

    # The late payment brings the plan back with its dates.
    usage.now = failed_at + timedelta(days=9)
    await payments.send(payments.provider.renew(subscription_id))
    found = await usage.entitlements(acme, owner)
    assert (found.is_in_force, found.interviews.limit, found.interviews.renews_at) == (True, 100, MARCH)


async def test_a_cancelled_plan_works_until_the_end_of_the_month(billing: Billing, payments: Payments) -> None:
    alice = await billing.person("alice")
    personal, usage = await billing.personal(alice), payments.usage
    subscription_id = await payments.buy(personal, alice)
    end = payments.provider.subscriptions[subscription_id].paid_period_end

    assert (await payments.request(alice, "PUT", personal, "/cancellation")).status_code == 202
    assert (await billing.entitlements(personal, alice))["payment"]["cancels_at"] is None
    await payments.send(payments.provider.report(subscription_id))
    assert (await usage.entitlements(personal, alice)).subscription.period_end == end

    assert (await payments.request(alice, "DELETE", personal, "/cancellation")).status_code == 202
    await payments.send(payments.provider.report(subscription_id))
    assert (await usage.entitlements(personal, alice)).subscription.period_end == end + timedelta(days=7)

    await payments.request(alice, "PUT", personal, "/cancellation")
    usage.now = end
    await payments.send(payments.provider.end(subscription_id))
    assert await payments.plan(personal, alice) == (Plan.PRO, False, 1)
    assert answer(await payments.request(alice, "PUT", personal, "/cancellation")) == (409, "NO_PAID_SUBSCRIPTION")


async def test_a_new_purchase_after_the_end(billing: Billing, payments: Payments) -> None:
    alice = await billing.person("alice")
    personal = await billing.personal(alice)
    first = await payments.buy(personal, alice)
    assert answer(await payments.request(alice, "POST", personal, "/checkout", json={"plan": "pro"})) == (
        409,
        "PAID_ONLINE",
    )
    await payments.send(payments.provider.end(first))
    payments.usage.now += timedelta(days=1)
    second = await payments.buy(personal, alice)
    # An old message about the first one does not take the new plan away.
    await payments.send(payments.provider.report(first))
    assert await payments.plan(personal, alice) == (Plan.PRO, True, 1)
    assert (await payments.usage.entitlements(personal, alice)).subscription.paid_subscription_id == second


@pytest.mark.parametrize("payment", ["waiting", "refused", "unavailable"])
async def test_seats_that_are_not_paid_leave_the_old_number(
    billing: Billing, payments: Payments, monkeypatch: pytest.MonkeyPatch, payment: Any
) -> None:
    owner = await billing.person("alice")
    acme, provider = await billing.organization(owner, seats=None), payments.provider
    subscription_id = await payments.buy(acme, owner, "team", 7)
    await payments.request(owner, "PUT", acme, "/seats", json={"seats": 4})
    await payments.send(provider.report(subscription_id))
    provider.seat_changes.clear()
    change_seats = LocalPaymentProvider.change_seats

    async def fail_to_charge(self: LocalPaymentProvider, *args: Any, charge: bool) -> Any:
        if charge:
            raise PaymentProviderError()
        return await change_seats(self, *args, charge=charge)

    if payment == "unavailable":
        monkeypatch.setattr(LocalPaymentProvider, "change_seats", fail_to_charge)
    else:
        provider.seats_payment = payment
    # Seven seats are paid until the end of the month, and the eighth is not.
    response = await payments.request(owner, "PUT", acme, "/seats", json={"seats": 8})
    expected = (502, "PAYMENT_PROVIDER_ERROR") if payment == "unavailable" else (402, "SEATS_NOT_PAID")
    assert answer(response) == expected
    found = provider.subscriptions[subscription_id]
    assert (found.seats, found.pending_seats) == (4, None)
    assert [change[1:] for change in provider.seat_changes if not change[2]] == [(7, False), (4, False)]
    await payments.send(provider.report(subscription_id))
    assert await payments.plan(acme, owner) == (Plan.TEAM, True, 4)
    assert await payments.issues() == []


async def test_a_payment_that_was_faster_than_its_answer_is_not_undone(
    billing: Billing, payments: Payments, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await billing.person("alice")
    acme, provider = await billing.organization(owner, seats=None), payments.provider
    subscription_id = await payments.buy(acme, owner, "team", 7)
    await payments.request(owner, "PUT", acme, "/seats", json={"seats": 4})
    await payments.send(provider.report(subscription_id))
    change_seats = LocalPaymentProvider.change_seats

    async def lose_the_answer(self: LocalPaymentProvider, *args: Any, charge: bool) -> Any:
        change = await change_seats(self, *args, charge=charge)
        if charge:
            raise PaymentProviderError()
        return change

    monkeypatch.setattr(LocalPaymentProvider, "change_seats", lose_the_answer)
    response = await payments.request(owner, "PUT", acme, "/seats", json={"seats": 8})
    assert (response.status_code, response.json()["seats"]) == (202, 8)
    assert provider.subscriptions[subscription_id].seats == 8


async def test_seats_that_cannot_be_restored_become_an_issue(
    billing: Billing, payments: Payments, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await billing.person("alice")
    acme, provider = await billing.organization(owner, seats=None), payments.provider
    subscription_id = await payments.buy(acme, owner, "team", 7)
    await payments.request(owner, "PUT", acme, "/seats", json={"seats": 4})
    await payments.send(provider.report(subscription_id))
    change_seats = LocalPaymentProvider.change_seats

    async def fail_after_the_first_step(self: LocalPaymentProvider, item: str, seats: int, *, charge: bool) -> Any:
        if seats != 7:
            raise PaymentProviderError()
        return await change_seats(self, item, seats, charge=charge)

    monkeypatch.setattr(LocalPaymentProvider, "change_seats", fail_after_the_first_step)
    response = await payments.request(owner, "PUT", acme, "/seats", json={"seats": 8})
    assert answer(response) == (402, "SEATS_NOT_PAID")
    details = {"agreed_seats": 4, "seats": 7}
    assert await payments.issues() == [("seats_not_restored", subscription_id, details, True)]


async def test_added_seats_that_wait_for_a_payment_are_visible(billing: Billing, payments: Payments) -> None:
    owner = await billing.person("alice")
    acme, provider = await billing.organization(owner, seats=None), payments.provider
    subscription_id = await payments.buy(acme, owner, "team", 3)
    provider.seats_payment = "waiting"

    async def add_seats(seats: int) -> dict[str, Any]:
        response = await payments.request(owner, "PUT", acme, "/seats", json={"seats": seats})
        assert response.status_code == 202, response.text
        await payments.send(provider.report(subscription_id))
        return dict(response.json())

    async def pending() -> tuple[int, int | None, bool]:
        found = await billing.entitlements(acme, owner)
        return found["seats"]["total"], found["payment"]["pending_seats"], bool(found["payment"]["pending_until"])

    body = await add_seats(5)
    assert (body["status"], body["seats"], body["pending_seats"]) == ("pending", 3, 5)
    assert body["pay_url"] and body["pending_until"]
    assert await pending() == (3, 5, True)
    assert await payments.check.check_subscriptions(provider) == []
    # The same number as now gives up the change, like the route for it.
    assert (await add_seats(3))["status"] == "accepted"
    assert await pending() == (3, None, False)
    await add_seats(6)
    for _ in range(2):
        assert (await payments.request(owner, "DELETE", acme, "/seats/pending")).status_code == 202
        await payments.send(provider.report(subscription_id))
        assert await pending() == (3, None, False)
    await add_seats(4)
    await payments.send(provider.pay_seats(subscription_id))
    assert await pending() == (4, None, False)


async def test_paid_seats_change_the_pool_by_the_rules_of_the_plan(billing: Billing, payments: Payments) -> None:
    owner = await billing.person("alice")
    acme, usage, provider = await billing.organization(owner, seats=None), payments.usage, payments.provider
    await billing.request_plan(acme, owner, "team_pilot")
    subscription_id = await payments.buy(acme, owner, "team", 5)
    assert (await usage.counters(acme, owner))[0] == 100

    async def change(seats: int) -> httpx.Response:
        response = await payments.request(owner, "PUT", acme, "/seats", json={"seats": seats})
        await payments.send(provider.report(subscription_id))
        return response

    for seats, pool in ((6, 120), (4, 120), (6, 120), (4, 120), (7, 140)):
        assert (await change(seats)).status_code == 202
        assert await payments.plan(acme, owner) == (Plan.TEAM, True, seats)
        assert (await usage.counters(acme, owner))[0] == pool
    # Six seats were paid once, so only the first and the seventh are charged.
    assert [change[1:] for change in provider.seat_changes] == [
        (6, True),
        (4, False),
        (6, False),
        (4, False),
        (6, False),
        (7, True),
    ]
    await change(3)
    usage.now = provider.subscriptions[subscription_id].paid_period_end + timedelta(minutes=1)
    await payments.send(provider.renew(subscription_id))
    assert (await usage.counters(acme, owner))[0] == 60

    await billing.try_invite(acme, owner, "boris")
    await billing.try_invite(acme, owner, "clara")
    assert answer(await payments.request(owner, "PUT", acme, "/seats", json={"seats": 2})) == (409, "SEATS_TAKEN")
    await payments.send(provider.fail_renewal(subscription_id))
    assert answer(await payments.request(owner, "PUT", acme, "/seats", json={"seats": 9})) == (409, "PAYMENT_OVERDUE")


async def test_what_cannot_be_bought(billing: Billing, payments: Payments) -> None:
    owner = await billing.person("alice")
    personal, acme = await billing.personal(owner), await billing.organization(owner, seats=3)

    async def buy(workspace_id: str, **body: Any) -> tuple[int, str]:
        return answer(await payments.request(owner, "POST", workspace_id, "/checkout", json=body))

    assert await buy(personal, plan="team", seats=3) == (409, "PLAN_NOT_AVAILABLE")
    assert await buy(acme, plan="pro") == (409, "PLAN_NOT_AVAILABLE")
    assert await buy(acme, plan="team_pilot") == (422, "VALIDATION_ERROR")
    # The platform team gave this plan, so a payment would be the second one for the same time.
    assert await buy(acme, plan="team", seats=3) == (409, "PLAN_ALREADY_ACTIVE")
    await billing.join(acme, owner, "boris")
    await billing.end_plan(acme)
    assert await buy(acme, plan="team") == (422, "PLAN_TERMS_INVALID")
    assert await buy(acme, plan="team", seats=1) == (409, "SEATS_TAKEN")
    assert await buy(personal, plan="pro", seats=2) == (422, "PLAN_TERMS_INVALID")
    assert answer(await payments.request(owner, "POST", personal, "/portal")) == (409, "NO_PAID_SUBSCRIPTION")
    assert payments.provider.checkouts == {}


async def test_the_platform_team_cannot_replace_a_paid_plan(billing: Billing, payments: Payments) -> None:
    owner = await billing.person("alice")
    acme = await billing.organization(owner, seats=None)
    # The requests for a pilot and for Team stay next to the payments.
    assert (await billing.request_plan(acme, owner, "team_pilot")).status_code == 201
    assert (await billing.request_plan(acme, owner, "team")).status_code == 201
    assert (await billing.assign(acme, "team_pilot")).status_code == 200
    subscription_id = await payments.buy(acme, owner, "team", 5)
    assert answer(await billing.assign(acme, "team", seats=9)) == (409, "PAID_ONLINE")
    await payments.send(payments.provider.end(subscription_id))
    assert (await billing.assign(acme, "team", seats=9)).status_code == 200
    await payments.send(payments.provider.report(subscription_id))
    assert await payments.plan(acme, owner) == (Plan.TEAM, True, 9)


@repeated
async def test_parallel_purchases_leave_one_open_page(
    billing: Billing, payments: Payments, monkeypatch: pytest.MonkeyPatch, attempt: int
) -> None:
    alice = await billing.person("alice")
    personal = await billing.personal(alice)
    monkeypatch.setattr(WorkspaceRepository, "count_seats", add_delay(WorkspaceRepository.count_seats))
    pages = await asyncio.gather(*(payments.checkout(personal, alice) for _ in range(5)))
    still_open = [page for page in pages if not payments.provider.checkouts[page].is_closed]
    assert len(still_open) == 1
    assert len({item.customer_id for item in payments.provider.checkouts.values()}) == 1
    payments.provider.pay_checkout(still_open[0])
    response = await payments.request(alice, "POST", personal, "/checkout", json={"plan": "pro"})
    assert answer(response) == (409, "PAYMENT_IN_PROGRESS")


async def test_a_second_live_subscription_becomes_an_issue(billing: Billing, payments: Payments) -> None:
    alice = await billing.person("alice")
    personal, provider = await billing.personal(alice), payments.provider
    first = await payments.buy(personal, alice)
    later = provider.subscriptions[first].started_at + timedelta(days=1)
    second = replace(provider.subscriptions[first], id="sub_by_hand", started_at=later)
    provider.subscriptions[second.id] = second
    await payments.send(provider.report(second.id))
    assert await payments.issues() == [
        ("duplicate_subscription", first, {"subscription_ids": [first, second.id]}, True)
    ]
    # When the first one ends, the second one continues the plan.
    await payments.send(provider.end(first))
    found = await payments.usage.entitlements(personal, alice)
    assert (found.is_in_force, found.subscription.paid_subscription_id) == (True, second.id)

    issues = (await billing.admin.request("GET", "/billing/admin/payment-issues?is_open=true")).json()
    assert (issues["total"], issues["issues"][0]["kind"]) == (1, "duplicate_subscription")
    path = f"/billing/admin/payment-issues/{issues['issues'][0]['id']}/resolve"
    assert (await alice.request("POST", path)).status_code == 403
    for _ in range(2):
        resolved = await billing.admin.request("POST", path)
        assert (resolved.status_code, resolved.json()["resolved_by"]) == (200, str(billing.admin.user_id))
    assert (await billing.admin.request("GET", "/billing/admin/payment-issues?is_open=true")).json()["total"] == 0
    missing = await billing.admin.request("POST", f"/billing/admin/payment-issues/{uuid4()}/resolve")
    assert answer(missing) == (404, "PAYMENT_ISSUE_NOT_FOUND")


async def test_foreign_and_unknown_subscriptions_change_nothing(billing: Billing, payments: Payments) -> None:
    alice = await billing.person("alice")
    personal, provider = await billing.personal(alice), payments.provider
    provider.pay_checkout(await payments.checkout(personal, alice))
    [ours] = provider.subscriptions.values()
    provider.subscriptions["foreign"] = replace(ours, id="foreign", workspace_id=None, plan=None)
    provider.subscriptions["unknown"] = replace(ours, id="unknown", plan=None)
    for subscription_id in ("foreign", "unknown", "missing"):
        assert (await payments.deliver(provider.report(subscription_id))).status_code == 204
    assert (await billing.entitlements(personal, alice))["plan"] == "trial"
    assert await payments.issues() == [("unknown_plan", "unknown", {}, True)]


async def test_the_daily_check_finds_every_difference(
    billing: Billing, payments: Payments, caplog: pytest.LogCaptureFixture
) -> None:
    owner = await billing.person("alice")
    personal, acme = await billing.personal(owner), await billing.organization(owner, seats=None)
    provider = payments.provider
    pro, team = await payments.buy(personal, owner), await payments.buy(acme, owner, "team", 5)
    assert await payments.check.check_subscriptions(provider) == []

    # Two messages were lost, somebody changed the plan by hand, and one subscription is new to Core.
    await provider.change_seats(team, 8, charge=True)
    provider.subscriptions["lost"] = replace(provider.subscriptions[pro], id="lost")
    await billing.identity.query(
        "UPDATE subscriptions SET period_end = period_end + interval '1 year' WHERE workspace_id = :id",
        id=UUID(personal),
    )
    with caplog.at_level(logging.ERROR):
        assert await payments.check() is False
    assert await payments.issues() == [
        ("subscription_mismatch", "lost", {"fields": ["missing_in_core"]}, True),
        ("subscription_mismatch", pro, {"fields": ["workspace_plan"]}, True),
        ("subscription_mismatch", team, {"fields": ["seats"]}, True),
    ]
    assert caplog.text.count("The payment provider and Core disagree") == 3
    # The check reports and repairs nothing.
    assert await payments.plan(acme, owner) == (Plan.TEAM, True, 5)

    # The provider sends the messages again. The repeated check does not multiply the issues, and closes the old ones.
    del provider.subscriptions["lost"]
    await payments.send(provider.report(team))
    await payments.check()
    assert [(item[1], item[3]) for item in await payments.issues()] == [("lost", False), (pro, True), (team, False)]
    await payments.send(provider.report(pro))
    del provider.subscriptions[team]
    await payments.check()
    assert [item[1:] for item in await payments.issues() if item[3]] == [
        (team, {"fields": ["missing_at_provider"]}, True)
    ]


async def test_a_message_during_the_check_is_not_a_difference(
    billing: Billing, payments: Payments, monkeypatch: pytest.MonkeyPatch
) -> None:
    alice = await billing.person("alice")
    personal, provider = await billing.personal(alice), payments.provider
    subscription_id = await payments.buy(personal, alice)
    find_all = PaymentRepository.find_all

    async def find_after_a_message(self: PaymentRepository) -> Any:
        await payments.send(provider.end(subscription_id))
        return await find_all(self)

    monkeypatch.setattr(PaymentRepository, "find_all", find_after_a_message)
    assert await payments.check.check_subscriptions(provider) == []


async def test_a_deleted_workspace_stops_paying(billing: Billing, payments: Payments) -> None:
    owner = await billing.person("alice")
    leaver = await billing.person("boris")
    acme, personal = await billing.organization(owner, seats=None), await billing.personal(leaver)
    kept = await payments.buy(await billing.personal(owner), owner)
    team, pro = await payments.buy(acme, owner, "team", 5), await payments.buy(personal, leaver)
    late = payments.provider.report(pro)
    assert (await owner.request("DELETE", f"/workspaces/{acme}")).status_code == 204
    assert (await leaver.request("DELETE", "/user/me/")).status_code == 204
    assert [item.fields for item in await payments.check.check_subscriptions(payments.provider)] == [
        ("workspace_closed",)
    ] * 2
    # One that the provider refuses does not stop the others.
    refused = payments.provider.subscriptions.pop(team)
    await payments.stop_payments()
    assert payments.provider.subscriptions[pro].status == PaymentStatus.ENDED
    payments.provider.subscriptions[team] = refused
    await payments.stop_payments()
    states = {key: item.status for key, item in payments.provider.subscriptions.items()}
    assert states == {kept: PaymentStatus.ACTIVE, team: PaymentStatus.ENDED, pro: PaymentStatus.ENDED}
    await payments.send(late)
    assert await payments.check.check_subscriptions(payments.provider) == []


@pytest.mark.parametrize("news_comes_before_the_task", [True, False])
async def test_a_page_that_was_paid_after_the_closing_becomes_an_issue(
    billing: Billing, payments: Payments, news_comes_before_the_task: bool
) -> None:
    owner, leaver = await billing.person("alice"), await billing.person("boris")
    acme, personal = await billing.organization(owner, seats=None), await billing.personal(leaver)
    pages = [await payments.checkout(acme, owner, "team", 3), await payments.checkout(personal, leaver)]
    assert (await owner.request("DELETE", f"/workspaces/{acme}")).status_code == 204
    assert (await leaver.request("DELETE", "/user/me/")).status_code == 204
    news = [payments.provider.pay_checkout(page) for page in pages]
    if news_comes_before_the_task:
        for webhook in news:
            await payments.send(webhook)
    await payments.stop_payments()
    team, pro = payments.provider.subscriptions
    assert await payments.issues() == [
        ("subscription_without_workspace", team, {"plan": "team", "seats": 3}, True),
        ("subscription_without_workspace", pro, {"plan": "pro", "seats": 1}, True),
    ]
    assert {item.status for item in payments.provider.subscriptions.values()} == {PaymentStatus.ENDED}
    for webhook in [*news, payments.provider.report(team), payments.provider.report(pro)]:
        await payments.send(webhook)
    await payments.stop_payments()
    assert len(await payments.issues()) == 2


async def test_the_pages_of_a_closed_workspace_are_closed(
    billing: Billing, payments: Payments, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner, leaver = await billing.person("alice"), await billing.person("boris")
    acme, personal = await billing.organization(owner, seats=3), await billing.personal(leaver)
    plan, pack = await payments.checkout(personal, leaver), await payments.pack_checkout(acme, owner)
    other = await payments.checkout(await billing.personal(owner), owner)
    bought = await payments.buy_pack(acme, owner)
    assert (await owner.request("DELETE", f"/workspaces/{acme}")).status_code == 204
    assert (await leaver.request("DELETE", "/user/me/")).status_code == 204

    async def fail(self: LocalPaymentProvider, checkout_id: str) -> None:
        raise PaymentProviderError()

    with monkeypatch.context() as patch:
        patch.setattr(LocalPaymentProvider, "close_checkout", fail)
        await payments.stop_payments()
    await payments.stop_payments()
    provider = payments.provider
    assert (provider.checkouts[plan].is_closed, provider.pack_checkouts[pack].is_closed) == (True, True)
    assert not provider.checkouts[other].is_closed
    # The pack that was bought before the closing is not a problem.
    assert (await payments.issues(), provider.pack_payments[bought].is_paid) == ([], True)
    [left] = await billing.identity.query("SELECT id FROM payment_checkouts")
    assert left.id == other


async def test_a_workspace_that_closes_during_the_purchase_gets_no_page(
    billing: Billing, payments: Payments, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await billing.person("alice")
    acme = await billing.organization(owner, seats=None)
    open_checkout = LocalPaymentProvider.open_plan_checkout

    async def open_and_close_workspace(self: LocalPaymentProvider, *args: Any) -> Any:
        assert (await owner.request("DELETE", f"/workspaces/{acme}")).status_code == 204
        return await open_checkout(self, *args)

    monkeypatch.setattr(LocalPaymentProvider, "open_plan_checkout", open_and_close_workspace)
    response = await payments.request(owner, "POST", acme, "/checkout", json={"plan": "team", "seats": 2})
    assert response.status_code == 404
    assert [item.is_closed for item in payments.provider.checkouts.values()] == [True]


@pytest.mark.parametrize("through_request", [True, False])
async def test_an_assigned_plan_closes_the_page_of_the_customer(
    billing: Billing, payments: Payments, through_request: bool
) -> None:
    owner = await billing.person("alice")
    acme = await billing.organization(owner, seats=None)
    request_id = (await billing.request_plan(acme, owner, "team")).json()["id"]
    terms = {"seats": 9, "period_end": NEXT_YEAR.isoformat()}

    async def assign() -> httpx.Response:
        if through_request:
            return await billing.admin.request("POST", f"/billing/admin/plan-requests/{request_id}/close", json=terms)
        return await billing.assign(acme, "team", **terms)

    paid_page = await payments.checkout(acme, owner, "team", 3)
    paid = payments.provider.pay_checkout(paid_page)
    # The news about the payment has not come yet.
    assert answer(await assign()) == (409, "PAYMENT_IN_PROGRESS")
    await payments.send(paid)
    assert answer(await assign()) == (409, "PAID_ONLINE")
    await payments.send(payments.provider.end(next(iter(payments.provider.subscriptions))))

    page = await payments.checkout(acme, owner, "team", 3)
    assert (await assign()).status_code == 200
    with pytest.raises(PaymentProviderError):
        payments.provider.pay_checkout(page)
    assert await payments.plan(acme, owner) == (Plan.TEAM, True, 9)


async def test_a_payment_does_not_replace_a_plan_of_the_platform_team(billing: Billing, payments: Payments) -> None:
    owner = await billing.person("alice")
    acme, provider = await billing.organization(owner, seats=None), payments.provider
    paid = provider.pay_checkout(await payments.checkout(acme, owner, "team", 3))
    [subscription_id] = provider.subscriptions
    # ``Usage`` has no provider, like a process where the payments were just switched off.
    await payments.usage.assign(acme, Plan.TEAM, seats=9)
    await payments.send(paid)
    assert await payments.plan(acme, owner) == (Plan.TEAM, True, 9)
    assert await payments.issues() == [("manual_plan_conflict", subscription_id, {"plan": "team"}, True)]
    assert [item.fields for item in await payments.check.check_subscriptions(provider)] == [("workspace_plan",)]
    await billing.identity.query("UPDATE payment_issues SET resolved_at = now()")
    await payments.send(provider.end(subscription_id))
    # The end of the subscription is the way out of the conflict, so it is not reported again.
    assert not any(is_open for _, _, _, is_open in await payments.issues())
    assert await payments.plan(acme, owner) == (Plan.TEAM, True, 9)
    assert await payments.check.check_subscriptions(provider) == []


async def test_a_paid_plan_of_the_other_kind_changes_nothing(billing: Billing, payments: Payments) -> None:
    owner = await billing.person("alice")
    personal, acme = await billing.personal(owner), await billing.organization(owner, seats=None)
    provider = payments.provider
    pro, team = await payments.buy(personal, owner), await payments.buy(acme, owner, "team", 4)
    provider.subscriptions[pro] = replace(provider.subscriptions[pro], plan=Plan.TEAM, seats=2)
    provider.subscriptions[team] = replace(provider.subscriptions[team], plan=Plan.PRO)
    for subscription_id in (pro, team):
        await payments.send(provider.report(subscription_id))
    assert await payments.plan(personal, owner) == (Plan.PRO, True, 1)
    assert await payments.plan(acme, owner) == (Plan.TEAM, True, 4)
    assert await payments.issues() == [
        ("wrong_plan", pro, {"plan": "team"}, True),
        ("wrong_plan", team, {"plan": "pro"}, True),
    ]
    assert [item.fields for item in await payments.check.check_subscriptions(provider)] == [("workspace_plan",)] * 2


async def test_without_a_provider_the_payments_are_off(settings: Settings, billing: Billing) -> None:
    owner = await billing.person("alice")
    workspace_ids = await billing.personal(owner), await billing.organization(owner)

    async def read_plans() -> list[Any]:
        """Everything that says which plan a workspace has and what was paid."""
        tables = ("subscriptions", "payment_customers", "payment_checkouts", "paid_subscriptions", "interview_packs")
        stored = [await billing.identity.query(f"SELECT * FROM {table} ORDER BY 1") for table in tables]
        return [stored, [await billing.entitlements(item, owner) for item in workspace_ids]]

    before = await read_plans()
    [subscriptions, *paid], _ = before
    assert {str(row.workspace_id) for row in subscriptions} >= set(workspace_ids)
    assert paid == [[]] * 4
    app = create_app(settings.model_copy(update={"payments": PaymentSettings()}))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://core") as client:
        owner.client = client
        off = (503, "PAYMENTS_UNAVAILABLE")
        for workspace_id, plan in zip(workspace_ids, ("pro", "team"), strict=True):
            path = f"/workspaces/{workspace_id}/billing"
            assert (await owner.request("GET", f"{path}/offers")).json() == {"plans": [], "packs": []}
            assert answer(await owner.request("POST", f"{path}/checkout", json={"plan": plan})) == off
            assert answer(await owner.request("POST", f"{path}/packs/checkout", json={"code": "small"})) == off
            assert answer(await owner.request("POST", f"{path}/portal")) == off
            assert answer(await owner.request("PUT", f"{path}/seats", json={"seats": 2})) == off
            assert answer(await owner.request("PUT", f"{path}/cancellation")) == off
        assert answer(await client.post("/api/v1/billing/webhook", content=b"{}")) == off
        assert await read_plans() == before
    await app.state.container.close()


def test_the_local_provider_needs_the_debug_mode(settings: Settings) -> None:
    with pytest.raises(ValueError, match="DEBUG"):
        create_app(settings.model_copy(update={"debug": False}))
