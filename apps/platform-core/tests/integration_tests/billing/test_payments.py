import asyncio
import logging
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
import pytest_asyncio

from platform_core.billing.adapters.payment_providers.local import LocalPaymentProvider, Webhook
from platform_core.billing.adapters.payment_repository import PaymentRepository
from platform_core.billing.domain.errors import InvalidWebhookError, PaymentProviderError
from platform_core.billing.domain.payments import PaymentStatus
from platform_core.billing.domain.plans import Plan
from platform_core.config import PaymentSettings, Settings
from platform_core.main import create_app
from platform_core.workspaces.repository import WorkspaceRepository
from tests.integration_tests.billing.conftest import Billing, Usage, answer
from tests.integration_tests.billing.payments import Payments
from tests.integration_tests.billing.test_seats import slow

JANUARY = datetime(2035, 1, 31, 12, tzinfo=UTC)
FEBRUARY = JANUARY.replace(month=2, day=28)
MARCH = JANUARY.replace(month=3)

repeated = pytest.mark.parametrize("attempt", range(3))


@pytest.fixture
def settings(settings: Settings) -> Settings:
    payments = PaymentSettings(
        provider="local",
        currency="usd",
        pro_price_id="price_pro",
        pro_price_amount=100,
        team_seat_price_id="price_seat",
        team_seat_price_amount=200,
    )
    return settings.model_copy(update={"payments": payments, "debug": True})


def provider_of(billing: Billing) -> LocalPaymentProvider:
    transport: Any = billing.identity.client._transport
    provider = transport.app.state.container.billing.payment_provider
    assert isinstance(provider, LocalPaymentProvider)
    return provider


@pytest_asyncio.fixture
async def payments(billing: Billing, usage: Usage) -> AsyncIterator[Payments]:
    tables = "TRUNCATE payment_events, payment_issues, paid_subscriptions CASCADE"
    yield Payments(billing, usage, provider_of(billing))
    # Nothing refers to a deleted workspace from these tables, so the common cleanup does not reach them.
    await billing.identity.query("UPDATE subscriptions SET paid_subscription_id = NULL")
    await billing.identity.query(tables.replace(" CASCADE", ", subscriptions CASCADE"))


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
    assert url.startswith("http://localhost:3000/workspace-plan?checkout=")

    paid = payments.provider.pay_checkout(url.split("=")[1])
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
    monkeypatch.setattr(PaymentRepository, "add_event", slow(PaymentRepository.add_event))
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
    monkeypatch.setattr(LocalPaymentProvider, "get_subscription", slow(LocalPaymentProvider.get_subscription))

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
        ("PUT", "/seats", {"seats": 6}),
        ("PUT", "/cancellation", None),
        ("DELETE", "/cancellation", None),
        ("POST", "/portal", None),
    ]
    for person, status in ((member, 403), (stranger, 404)):
        for method, path, body in calls:
            response = await payments.request(person, method, acme, path, json=body)
            assert response.status_code == status, (path, response.text)
    assert payments.provider.checkouts == {}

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
    monkeypatch.setattr(WorkspaceRepository, "count_seats", slow(WorkspaceRepository.count_seats))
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
    assert await payments.check.check(provider) == []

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
    assert await payments.check.check(provider) == []


async def test_a_deleted_workspace_stops_paying(billing: Billing, payments: Payments) -> None:
    owner = await billing.person("alice")
    leaver = await billing.person("boris")
    acme, personal = await billing.organization(owner, seats=None), await billing.personal(leaver)
    kept = await payments.buy(await billing.personal(owner), owner)
    team, pro = await payments.buy(acme, owner, "team", 5), await payments.buy(personal, leaver)
    late = payments.provider.report(pro)
    assert (await owner.request("DELETE", f"/workspaces/{acme}")).status_code == 204
    assert (await leaver.request("DELETE", "/user/me/")).status_code == 204
    assert [item.fields for item in await payments.check.check(payments.provider)] == [("workspace_closed",)] * 2
    await payments.end_orphans()
    states = {key: item.status for key, item in payments.provider.subscriptions.items()}
    assert states == {kept: PaymentStatus.ACTIVE, team: PaymentStatus.ENDED, pro: PaymentStatus.ENDED}
    await payments.send(late)
    assert await payments.check.check(payments.provider) == []


async def test_without_a_provider_the_payments_are_off(settings: Settings, billing: Billing) -> None:
    owner = await billing.person("alice")
    app = create_app(settings.model_copy(update={"payments": PaymentSettings()}))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://core") as client:
        owner.client = client
        path = f"/workspaces/{await billing.personal(owner)}/billing"
        assert (await owner.request("GET", f"{path}/offers")).json() == {"plans": []}
        off = (503, "PAYMENTS_UNAVAILABLE")
        assert answer(await owner.request("POST", f"{path}/checkout", json={"plan": "pro"})) == off
        assert answer(await owner.request("POST", f"{path}/portal")) == off
        assert answer(await owner.request("PUT", f"{path}/seats", json={"seats": 2})) == off
        assert answer(await owner.request("PUT", f"{path}/cancellation")) == off
        assert answer(await client.post("/api/v1/billing/webhook", content=b"{}")) == off
    await app.state.container.close()


def test_the_local_provider_needs_the_debug_mode(settings: Settings) -> None:
    with pytest.raises(ValueError, match="DEBUG"):
        create_app(settings.model_copy(update={"debug": False}))
