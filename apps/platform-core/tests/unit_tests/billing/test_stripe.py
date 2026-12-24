"""The adapter against recorded shapes of the Stripe API. Nothing connects to Stripe."""

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qsl
from uuid import UUID

import httpx
import pytest
from pydantic import ValidationError

from platform_core.billing.adapters.payment_providers.signatures import sign
from platform_core.billing.adapters.payment_providers.stripe import API_URL, StripePaymentProvider, create_stripe_client
from platform_core.billing.domain.errors import InvalidWebhookError, PaymentProviderError, SeatsNotPaidError
from platform_core.billing.domain.packs import PackOffer
from platform_core.billing.domain.payments import DisputeStatus, PaymentDispute, PaymentStatus
from platform_core.billing.domain.plans import Plan, PlanPrice
from platform_core.config import PaymentSettings

NOW = datetime(2026, 12, 23, 12, tzinfo=UTC)
WORKSPACE = UUID("00000000-0000-4000-8000-000000000001")
SECRET = "endpoint-secret"
PAGE = "https://app.example.com/plan"
PRICES = {Plan.PRO: PlanPrice("price_pro", 100, "usd"), Plan.TEAM: PlanPrice("price_seat", 200, "usd")}

type Answer = tuple[int, dict[str, Any]]


class Stripe:
    """Answers the requests in order and remembers them."""

    def __init__(self, *answers: Answer) -> None:
        self.answers = list(answers)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        status, body = self.answers.pop(0)
        return httpx.Response(status, json=body)

    def sent(self) -> list[tuple[str, str, dict[str, str]]]:
        prefix = httpx.URL(API_URL).path
        return [
            (item.method, item.url.path.removeprefix(prefix), dict(parse_qsl(item.content.decode(), True)))
            for item in self.requests
        ]


def provider(handler: Callable[[httpx.Request], httpx.Response]) -> StripePaymentProvider:
    client = httpx.AsyncClient(base_url=API_URL, transport=httpx.MockTransport(handler))
    return StripePaymentProvider(client, SECRET, PRICES, PAGE, lambda: NOW)


def subscription(**changes: Any) -> dict[str, Any]:
    item = {
        "id": "si_1",
        "quantity": 5,
        "price": {"id": "price_seat"},
        "current_period_start": 1767182400,
        "current_period_end": 1769860800,
    }
    return {
        "id": "sub_1",
        "object": "subscription",
        "customer": "cus_1",
        "status": "active",
        "metadata": {"workspace_id": str(WORKSPACE), "plan": "team"},
        "items": {"object": "list", "data": [item]},
        "billing_cycle_anchor": 1767182400,
        "cancel_at": None,
        "cancel_at_period_end": False,
        "cancellation_details": {"reason": None},
        "ended_at": None,
        **changes,
    }


async def test_a_plan_checkout_carries_the_workspace_and_configured_pages() -> None:
    stripe = Stripe((200, {"id": "cs_1", "url": "https://checkout.stripe.com/c/cs_1"}))
    checkout = await provider(stripe).open_plan_checkout("cus_1", WORKSPACE, Plan.TEAM, 5)
    assert (checkout.id, checkout.url) == ("cs_1", "https://checkout.stripe.com/c/cs_1")
    assert stripe.sent() == [
        (
            "POST",
            "/checkout/sessions",
            {
                "mode": "subscription",
                "customer": "cus_1",
                "line_items[0][price]": "price_seat",
                "line_items[0][quantity]": "5",
                "subscription_data[metadata][workspace_id]": str(WORKSPACE),
                "subscription_data[metadata][plan]": "team",
                "success_url": f"{PAGE}?workspace_id={WORKSPACE}&payment=success",
                "cancel_url": f"{PAGE}?workspace_id={WORKSPACE}&payment=cancelled",
            },
        )
    ]
    assert stripe.requests[0].headers["Idempotency-Key"]


async def test_a_customer_is_only_the_id_of_the_workspace() -> None:
    stripe = Stripe((200, {"id": "cus_1"}))
    assert await provider(stripe).create_customer(WORKSPACE) == "cus_1"
    assert stripe.sent() == [("POST", "/customers", {"metadata[workspace_id]": str(WORKSPACE)})]
    assert stripe.requests[0].headers["Idempotency-Key"] == f"customer-{WORKSPACE}"


async def test_the_client_sends_the_key_and_the_pinned_version() -> None:
    client = create_stripe_client("key")
    assert client.headers["Authorization"] == "Bearer key"
    assert client.headers["Stripe-Version"] == "2026-12-16.endive"
    await client.aclose()


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({}, PaymentStatus.ACTIVE),
        ({"status": "past_due"}, PaymentStatus.PAST_DUE),
        ({"status": "unpaid"}, PaymentStatus.PAST_DUE),
        ({"status": "incomplete"}, PaymentStatus.PENDING),
        ({"status": "incomplete_expired", "ended_at": 1767200000}, PaymentStatus.EXPIRED),
        ({"status": "canceled", "ended_at": 1767200000}, PaymentStatus.ENDED),
    ],
)
async def test_the_state_of_a_subscription(changes: dict[str, Any], expected: PaymentStatus) -> None:
    found = await provider(Stripe((200, subscription(**changes)))).get_subscription("sub_1")
    assert found is not None
    assert (found.status, found.plan, found.seats, found.workspace_id) == (expected, Plan.TEAM, 5, WORKSPACE)
    assert found.started_at == datetime(2025, 12, 31, 12, tzinfo=UTC)
    assert found.paid_period_end == datetime(2026, 1, 31, 12, tzinfo=UTC)
    assert (found.cancels_at, found.ended_unpaid) == (None, False)


async def test_the_end_of_a_subscription_has_two_forms_and_a_reason() -> None:
    at_period_end, by_date, unpaid = (
        subscription(cancel_at_period_end=True),
        subscription(cancel_at=1767200000),
        subscription(status="canceled", ended_at=1767200000, cancellation_details={"reason": "payment_failed"}),
    )
    stripe = provider(Stripe((200, at_period_end), (200, by_date), (200, unpaid)))
    found = [await stripe.get_subscription("sub_1") for _ in range(3)]
    assert [item and item.cancels_at and item.cancels_at.timestamp() for item in found] == [
        1769860800,
        1767200000,
        None,
    ]
    assert [item and item.ended_unpaid for item in found] == [False, False, True]


async def test_foreign_and_old_subscriptions() -> None:
    foreign = subscription(metadata={}, items={"data": [{**subscription()["items"]["data"][0], "price": {"id": "x"}}]})
    old_price = subscription(items=foreign["items"])
    stripe = provider(Stripe((200, foreign), (200, old_price), (404, {"error": {"code": "resource_missing"}})))
    first, second = await stripe.get_subscription("sub_1"), await stripe.get_subscription("sub_1")
    assert first is not None and (first.workspace_id, first.plan) == (None, None)
    assert second is not None and second.plan == Plan.TEAM
    assert await stripe.get_subscription("sub_1") is None


@pytest.mark.parametrize(
    ("charge", "expected"),
    [
        (
            True,
            {
                "proration_behavior": "always_invoice",
                "payment_behavior": "pending_if_incomplete",
                "expand[]": "latest_invoice",
            },
        ),
        (False, {"proration_behavior": "none"}),
    ],
)
async def test_added_seats_wait_for_the_payment(charge: bool, expected: dict[str, str]) -> None:
    stripe = Stripe((200, subscription()), (200, subscription()))
    await provider(stripe).change_seats("sub_1", 7, charge=charge)
    form = {"items[0][id]": "si_1", "items[0][quantity]": "7", **expected}
    assert stripe.sent()[1] == ("POST", "/subscriptions/sub_1", form)


async def test_added_seats_that_are_not_paid() -> None:
    pending = {"expires_at": 1767200000, "subscription_items": [{"id": "si_1", "quantity": 7}]}
    waiting = subscription(pending_update=pending, latest_invoice={"hosted_invoice_url": "https://invoice"})
    change = await provider(Stripe((200, subscription()), (200, waiting))).change_seats("sub_1", 7, charge=True)
    found = change.subscription
    assert (found.seats, found.pending_seats, change.pay_url) == (5, 7, "https://invoice")
    assert found.pending_until == datetime.fromtimestamp(1767200000, UTC)

    refused = Stripe((200, subscription()), (402, {"error": {"code": "card_declined"}}))
    with pytest.raises(SeatsNotPaidError):
        await provider(refused).change_seats("sub_1", 7, charge=True)


async def test_the_renewal_is_switched_in_the_form_that_stripe_stores() -> None:
    changed = (200, subscription())
    stripe = Stripe(changed, (200, subscription(cancel_at_period_end=True, cancel_at=1769860800)), changed)
    await provider(stripe).set_renewal("sub_1", renews=False)
    await provider(stripe).set_renewal("sub_1", renews=True)
    by_date = Stripe((200, subscription(cancel_at=1767200000)), changed)
    await provider(by_date).set_renewal("sub_1", renews=True)
    forms = [form for method, _, form in stripe.sent() + by_date.sent() if method == "POST"]
    assert forms == [{"cancel_at_period_end": "true"}, {"cancel_at_period_end": "false"}, {"cancel_at": ""}]


async def test_closing_a_checkout_finds_a_payment_that_was_faster() -> None:
    def session(status: str, subscription_id: str | None = None) -> Answer:
        content = {"id": "cs_1", "status": status, "subscription": subscription_id, "payment_intent": None}
        return 200, content

    refused = (400, {"error": {"code": None}})
    assert await provider(Stripe(session("open"), session("expired"))).close_checkout("cs_1") is None
    assert await provider(Stripe(session("expired"))).close_checkout("cs_1") is None
    assert await provider(Stripe(session("complete", "sub_1"))).close_checkout("cs_1") == "sub_1"
    pack = {"id": "cs_1", "status": "complete", "subscription": None, "payment_intent": "pi_1"}
    assert await provider(Stripe((200, pack))).close_checkout("cs_1") == "pi_1"
    faster = Stripe(session("open"), refused, session("complete", "sub_1"))
    assert await provider(faster).close_checkout("cs_1") == "sub_1"


async def test_the_list_has_every_page() -> None:
    stripe = Stripe(
        (200, {"data": [subscription()], "has_more": True}),
        (200, {"data": [subscription(id="sub_2")], "has_more": False}),
    )
    assert [item.id async for item in provider(stripe).list_subscriptions()] == ["sub_1", "sub_2"]
    assert [request.url.params.get("starting_after") for request in stripe.requests] == [None, "sub_1"]
    assert {request.url.params["status"] for request in stripe.requests} == {"all"}


async def test_ending_is_safe_to_repeat() -> None:
    ended = subscription(status="canceled", ended_at=1767200000)
    stripe = Stripe((200, subscription()), (200, ended), (200, ended), (200, ended))
    assert (await provider(stripe).end_now("sub_1")).status == PaymentStatus.ENDED
    assert (await provider(stripe).end_now("sub_1")).status == PaymentStatus.ENDED
    assert [method for method, _, _ in stripe.sent()] == ["GET", "DELETE", "GET", "GET"]


def payment(**changes: Any) -> dict[str, Any]:
    metadata = {"workspace_id": str(WORKSPACE), "pack_interviews": "10", "pack_valid_days": "90"}
    base = {"id": "pi_1", "status": "succeeded", "amount": 900, "created": 1767182400, "metadata": metadata}
    return {**base, **changes}


def refunds(*items: tuple[int, str], has_more: bool = False) -> Answer:
    data = [{"id": f"re_{amount}", "amount": amount, "status": status} for amount, status in items]
    return 200, {"data": data, "has_more": has_more}


async def test_a_pack_checkout_stores_what_was_sold() -> None:
    stripe = Stripe((200, {"id": "cs_1", "url": "https://checkout.stripe.com/c/cs_1"}))
    await provider(stripe).open_pack_checkout("cus_1", WORKSPACE, PackOffer("large", 10, 90, PRICES[Plan.PRO]))
    assert stripe.sent()[0][2] == {
        "mode": "payment",
        "customer": "cus_1",
        "line_items[0][price]": "price_pro",
        "line_items[0][quantity]": "1",
        "payment_intent_data[metadata][workspace_id]": str(WORKSPACE),
        "payment_intent_data[metadata][pack_interviews]": "10",
        "payment_intent_data[metadata][pack_valid_days]": "90",
        "success_url": f"{PAGE}?workspace_id={WORKSPACE}&payment=success",
        "cancel_url": f"{PAGE}?workspace_id={WORKSPACE}&payment=cancelled",
    }


async def test_the_state_of_a_pack_payment() -> None:
    first, second = refunds((90, "succeeded"), (400, "failed"), has_more=True), refunds(
        (10, "pending"), (5, "canceled")
    )
    disputes = refunds((50, "won"), (90, "lost"), (180, "under_review"), (300, "warning_needs_response"))
    stripe = Stripe(
        (200, payment()), first, second, disputes, (200, payment(status="processing")), refunds(), refunds()
    )
    found = await provider(stripe).get_pack_payment("pi_1")
    assert found is not None
    assert (found.workspace_id, found.interviews, found.valid_days, found.is_paid) == (WORKSPACE, 10, 90, True)
    assert (found.paid_at, found.amount, found.refunded_amount) == (datetime(2025, 12, 31, 12, tzinfo=UTC), 900, 100)
    assert (found.disputed_amount, found.refunded_interviews) == (270, 5)
    unpaid = await provider(stripe).get_pack_payment("pi_1")
    assert unpaid is not None and not unpaid.is_paid


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        ("warning_needs_response", DisputeStatus.INQUIRY),
        ("needs_response", DisputeStatus.OPEN),
        ("appeal_under_review", DisputeStatus.OPEN),
        ("lost", DisputeStatus.LOST),
        ("won", DisputeStatus.CLOSED),
        ("prevented", DisputeStatus.CLOSED),
    ],
)
async def test_the_state_of_a_dispute(status: str, expected: DisputeStatus) -> None:
    content = {"id": "du_1", "status": status, "amount": 900, "payment_intent": None, "charge": {"customer": "cus_1"}}
    stripe = Stripe((200, content), (404, {}))
    assert await provider(stripe).get_dispute("du_1") == PaymentDispute("du_1", None, "cus_1", expected, 900)
    assert stripe.requests[0].url.params["expand[]"] == "charge"
    assert await provider(stripe).get_dispute("du_1") is None


async def test_payments_for_something_else_are_not_packs() -> None:
    invoice = payment(id="pi_2", metadata={})
    stripe = Stripe((200, invoice), (404, {}), (200, {"data": [invoice, payment()], "has_more": False}))
    assert await provider(stripe).get_pack_payment("pi_2") is None
    assert await provider(stripe).get_pack_payment("pi_3") is None
    assert [item async for item in provider(stripe).list_pack_payments(NOW)] == ["pi_1"]
    assert stripe.requests[-1].url.params["created[gte]"] == str(int(NOW.timestamp()))


@pytest.mark.parametrize(
    ("event_type", "content"),
    [
        ("checkout.session.completed", {"id": "cs_1", "subscription": None, "payment_intent": "pi_1"}),
        ("checkout.session.async_payment_succeeded", {"id": "cs_1", "subscription": None, "payment_intent": "pi_1"}),
        ("refund.created", {"id": "re_1", "payment_intent": "pi_1"}),
        ("refund.failed", {"id": "re_1", "payment_intent": "pi_1"}),
        ("charge.dispute.created", {"id": "du_1", "payment_intent": "pi_1"}),
        ("charge.dispute.closed", {"id": "du_1", "payment_intent": "pi_1"}),
        ("charge.refunded", {"id": "ch_1", "payment_intent": "pi_1"}),
    ],
)
def test_a_signed_event_names_the_payment(event_type: str, content: dict[str, Any]) -> None:
    body = json.dumps({"id": "evt_1", "type": event_type, "data": {"object": content}}).encode()
    event = read(body, sign(body, SECRET, NOW))
    assert (event.subscription_id, event.payment_id) == (None, "pi_1")
    assert event.dispute_id == ("du_1" if "dispute" in event_type else None)


async def test_the_portal_returns_to_the_workspace() -> None:
    stripe = Stripe((200, {"url": "https://billing.stripe.com/p/1"}))
    assert await provider(stripe).open_portal("cus_1", WORKSPACE) == "https://billing.stripe.com/p/1"
    assert stripe.sent()[0][2] == {"customer": "cus_1", "return_url": f"{PAGE}?workspace_id={WORKSPACE}"}


async def test_a_failure_does_not_leak_the_answer(caplog: pytest.LogCaptureFixture) -> None:
    def disconnect(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route")

    for handler in (Stripe((402, {"error": {"code": "card_declined", "message": "private"}})), disconnect):
        with pytest.raises(PaymentProviderError):
            await provider(handler).open_portal("cus_1", WORKSPACE)
    assert "card_declined" in caplog.text and "private" not in caplog.text


EVENT = {"id": "evt_1", "type": "customer.subscription.updated", "data": {"object": {"id": "sub_1"}}}


def read(body: bytes, header: str | None) -> Any:
    return provider(Stripe()).read_event(body, httpx.Headers({"Stripe-Signature": header} if header else {}))


@pytest.mark.parametrize(
    ("event_type", "content", "subscription_id"),
    [
        ("customer.subscription.updated", {"id": "sub_1"}, "sub_1"),
        ("checkout.session.completed", {"id": "cs_1", "subscription": "sub_1"}, "sub_1"),
        ("checkout.session.completed", {"id": "cs_1", "subscription": None}, None),
        ("invoice.created", {"id": "in_1"}, None),
    ],
)
def test_a_signed_event_names_the_subscription(
    event_type: str, content: dict[str, Any], subscription_id: str | None
) -> None:
    body = json.dumps({"id": "evt_1", "type": event_type, "data": {"object": content}}).encode()
    event = read(body, sign(body, SECRET, NOW))
    assert (event.id, event.type, event.subscription_id) == ("evt_1", event_type, subscription_id)


def test_the_signature_is_the_one_that_stripe_describes() -> None:
    # HMAC-SHA256 of "1798765432.{}" with the key "whsec_test", computed with openssl.
    signature = sign(b"{}", "whsec_test", datetime.fromtimestamp(1798765432, UTC))
    assert signature == "t=1798765432,v1=be292db3215c89b6b43abdf38e5f783899eecb6adede0cc5bb787e548a967895"


def test_only_a_fresh_signature_of_this_body_is_accepted() -> None:
    body = json.dumps(EVENT).encode()
    good = sign(body, SECRET, NOW)
    timestamp, signature = good.split(",")
    digest = signature.removeprefix("v1=")
    # During the change of the secret there are two signatures, and the debug entries can appear in any place.
    assert read(body, f"payload=a25aefc6,{timestamp},v1={'0' * 64},{signature},v0=x").id == "evt_1"
    rejected = [
        None,
        "",
        "garbage",
        timestamp,
        signature,
        f"{timestamp},v0={digest}",
        f"{timestamp},v1={'0' * 64}",
        f"{timestamp},v1=é",
        f"t=1,{signature}",
        f"t=²,{signature}",
        sign(body, "another secret", NOW),
        sign(body + b" ", SECRET, NOW),
        sign(body, SECRET, NOW - timedelta(minutes=6)),
        sign(body, SECRET, NOW + timedelta(minutes=6)),
    ]
    for header in rejected:
        with pytest.raises(InvalidWebhookError):
            check(body, header)


def check(body: bytes, header: str | None) -> None:
    provider(Stripe()).read_event(body, {"stripe-signature": header} if header is not None else {})


@pytest.mark.parametrize("body", [b"", b"[]", b"{}", b'{"id": "evt_1", "type": "x", "data": null}'])
def test_a_signed_body_that_is_not_an_event_is_rejected(body: bytes) -> None:
    with pytest.raises(InvalidWebhookError):
        read(body, sign(body, SECRET, NOW))


def test_payments_are_off_and_have_no_prices_by_default() -> None:
    settings = PaymentSettings()
    assert (settings.provider, settings.currency, settings.pro_price_id, settings.pro_price_amount) == (
        None,
        "",
        "",
        None,
    )


PACK = {"code": "small", "interviews": 3, "valid_days": 30, "price_id": "price_small", "amount": 300}


def test_packs_come_from_one_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PAYMENTS_PACKS", "")
    assert PaymentSettings().packs == ()
    monkeypatch.setenv("PAYMENTS_CURRENCY", "usd")
    monkeypatch.setenv("PAYMENTS_PACKS", json.dumps([PACK]))
    assert [item.model_dump() for item in PaymentSettings().packs] == [PACK]


@pytest.mark.parametrize(
    "values",
    [
        {"provider": "stripe"},
        {"provider": "stripe", "stripe_secret_key": "key"},
        {"pro_price_id": "price_pro"},
        {"pro_price_id": "price_pro", "pro_price_amount": 100},
        {"pro_price_amount": 100, "currency": "usd"},
        {"currency": "USD"},
        {"packs": [PACK]},
        {"packs": [PACK, PACK], "currency": "usd"},
        {"packs": [{**PACK, "interviews": 0}], "currency": "usd"},
        {"packs": [{**PACK, "price_id": ""}], "currency": "usd"},
    ],
)
def test_an_incomplete_configuration_stops_the_start(values: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        PaymentSettings(**values)
