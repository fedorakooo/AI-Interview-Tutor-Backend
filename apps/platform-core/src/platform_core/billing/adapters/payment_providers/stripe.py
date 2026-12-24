"""Stripe over its HTTP API. The version is pinned, because the fields of a subscription differ between versions."""

import json
import logging
from collections.abc import AsyncIterator, Mapping
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import httpx

from platform_core.billing.adapters.payment_providers.signatures import SIGNATURE_HEADER, check_signature
from platform_core.billing.application.payment_interfaces import Checkout, IPaymentProvider, SeatsChange
from platform_core.billing.domain.errors import InvalidWebhookError, PaymentProviderError, SeatsNotPaidError
from platform_core.billing.domain.packs import PackOffer, PackPayment
from platform_core.billing.domain.payments import (
    DisputeStatus,
    PaymentDispute,
    PaymentEvent,
    PaymentStatus,
    ProviderSubscription,
)
from platform_core.billing.domain.plans import Plan, PlanPrice
from platform_core.platform.clock import Clock
from platform_core.platform.links import link_to_workspace

logger = logging.getLogger(__name__)

API_URL = "https://api.stripe.com/v1"
API_VERSION = "2026-12-16.endive"
PAGE_SIZE = 100

STATUSES = {
    "incomplete": PaymentStatus.PENDING,
    # A trial of Stripe that ended without a card. Core never starts one.
    "paused": PaymentStatus.PENDING,
    "trialing": PaymentStatus.ACTIVE,
    "active": PaymentStatus.ACTIVE,
    "past_due": PaymentStatus.PAST_DUE,
    "unpaid": PaymentStatus.PAST_DUE,
    "canceled": PaymentStatus.ENDED,
    "incomplete_expired": PaymentStatus.EXPIRED,
}

DISPUTE_STATUSES = {
    "warning_needs_response": DisputeStatus.INQUIRY,
    "warning_under_review": DisputeStatus.INQUIRY,
    "needs_response": DisputeStatus.OPEN,
    "under_review": DisputeStatus.OPEN,
    "appeal_needs_response": DisputeStatus.OPEN,
    "appeal_under_review": DisputeStatus.OPEN,
    "lost": DisputeStatus.LOST,
    "won": DisputeStatus.CLOSED,
    "warning_closed": DisputeStatus.CLOSED,
    "prevented": DisputeStatus.CLOSED,
}

PAYMENT_EVENTS = ("charge.dispute.", "checkout.session.", "refund.", "charge.refund")

type Form = dict[str, str]


class StripePaymentProvider(IPaymentProvider):
    def __init__(
        self,
        client: httpx.AsyncClient,
        webhook_secret: str,
        prices: Mapping[Plan, PlanPrice],
        page_url: str,
        clock: Clock,
    ) -> None:
        self._client = client
        self._webhook_secret = webhook_secret
        self._prices = prices
        self._page_url = page_url
        self._clock = clock

    async def create_customer(self, workspace_id: UUID) -> str:
        form = {"metadata[workspace_id]": str(workspace_id)}
        return str((await self._post("/customers", form, idempotency_key=f"customer-{workspace_id}"))["id"])

    async def open_plan_checkout(self, customer_id: str, workspace_id: UUID, plan: Plan, seats: int) -> Checkout:
        form = {
            "mode": "subscription",
            "customer": customer_id,
            "line_items[0][price]": self._prices[plan].price_id,
            "line_items[0][quantity]": str(seats),
            "subscription_data[metadata][workspace_id]": str(workspace_id),
            "subscription_data[metadata][plan]": plan,
        }
        return await self._open_checkout(form, workspace_id)

    async def open_pack_checkout(self, customer_id: str, workspace_id: UUID, pack: PackOffer) -> Checkout:
        form = {
            "mode": "payment",
            "customer": customer_id,
            "line_items[0][price]": pack.price.price_id,
            "line_items[0][quantity]": "1",
            "payment_intent_data[metadata][workspace_id]": str(workspace_id),
            "payment_intent_data[metadata][pack_interviews]": str(pack.interviews),
            "payment_intent_data[metadata][pack_valid_days]": str(pack.valid_days),
        }
        return await self._open_checkout(form, workspace_id)

    async def close_checkout(self, checkout_id: str) -> str | None:
        path = f"/checkout/sessions/{checkout_id}"
        found = await self._get(path)
        if found is not None and found["status"] == "open":
            response = await self._send("POST", f"{path}/expire")
            if response.is_success:
                return None
            # The customer could pay after the first read.
            found = await self._get(path)
        if found is None or found["status"] == "expired":
            return None
        if found["status"] == "complete" and (bought := found["subscription"] or found["payment_intent"]):
            return str(bought)
        raise PaymentProviderError()

    async def open_portal(self, customer_id: str, workspace_id: UUID) -> str:
        form = {"customer": customer_id, "return_url": link_to_workspace(self._page_url, workspace_id)}
        return str((await self._post("/billing_portal/sessions", form))["url"])

    async def change_seats(self, subscription_id: str, seats: int, *, charge: bool) -> SeatsChange:
        found = await self._get(_path(subscription_id))
        if found is None:
            raise PaymentProviderError()
        form = {
            "items[0][id]": found["items"]["data"][0]["id"],
            "items[0][quantity]": str(seats),
            "proration_behavior": "always_invoice" if charge else "none",
        }
        if charge:
            form |= {"payment_behavior": "pending_if_incomplete", "expand[]": "latest_invoice"}
        response = await self._send("POST", _path(subscription_id), data=form)
        if response.status_code == httpx.codes.PAYMENT_REQUIRED:
            raise SeatsNotPaidError()
        content = await self._read(response)
        changed = self._to_subscription(content)
        is_pending = charge and changed.pending_seats is not None
        return SeatsChange(changed, content["latest_invoice"]["hosted_invoice_url"] if is_pending else None)

    async def set_renewal(self, subscription_id: str, *, renews: bool) -> None:
        form = {"cancel_at_period_end": "false" if renews else "true"}
        if renews:
            found = await self._get(_path(subscription_id))
            if found is not None and found["cancel_at"] and not found["cancel_at_period_end"]:
                # The portal can store the end as a date, and Stripe does not accept both parameters together.
                form = {"cancel_at": ""}
        await self._post(_path(subscription_id), form)

    async def end_now(self, subscription_id: str) -> ProviderSubscription:
        found = await self.get_subscription(subscription_id)
        if found is not None and found.status not in (PaymentStatus.ENDED, PaymentStatus.EXPIRED):
            await self._read(await self._send("DELETE", _path(subscription_id)))
            found = await self.get_subscription(subscription_id)
        if found is None:
            raise PaymentProviderError()
        return found

    async def get_subscription(self, subscription_id: str) -> ProviderSubscription | None:
        found = await self._get(_path(subscription_id))
        return self._to_subscription(found) if found else None

    async def list_subscriptions(self) -> AsyncIterator[ProviderSubscription]:
        async for item in self._list("/subscriptions", {"status": "all"}):
            yield self._to_subscription(item)

    async def get_pack_payment(self, payment_id: str) -> PackPayment | None:
        found = await self._get(f"/payment_intents/{payment_id}")
        if found is None or not _is_for_pack(found):
            return None
        metadata, refunded, disputed = found["metadata"], 0, 0
        # A payment has the refunds that are on their way, and a failed one returns the interviews.
        async for item in self._list("/refunds", {"payment_intent": payment_id}):
            if item["status"] not in ("failed", "canceled"):
                refunded += item["amount"]
        async for item in self._list("/disputes", {"payment_intent": payment_id}):
            if DISPUTE_STATUSES[item["status"]].takes_money:
                disputed += item["amount"]
        return PackPayment(
            id=found["id"],
            workspace_id=UUID(metadata["workspace_id"]),
            interviews=int(metadata["pack_interviews"]),
            valid_days=int(metadata["pack_valid_days"]),
            is_paid=found["status"] == "succeeded",
            paid_at=_to_time(found["created"]),
            amount=found["amount"],
            refunded_amount=refunded,
            disputed_amount=disputed,
        )

    async def get_dispute(self, dispute_id: str) -> PaymentDispute | None:
        # The dispute itself does not name the customer.
        found = await self._get(f"/disputes/{dispute_id}", {"expand[]": "charge"})
        if found is None:
            return None
        return PaymentDispute(
            id=found["id"],
            payment_id=found["payment_intent"],
            customer_id=found["charge"]["customer"],
            status=DISPUTE_STATUSES[found["status"]],
            amount=found["amount"],
        )

    async def list_pack_payments(self, since: datetime) -> AsyncIterator[str]:
        async for item in self._list("/payment_intents", {"created[gte]": str(int(since.timestamp()))}):
            if _is_for_pack(item):
                yield str(item["id"])

    def read_event(self, body: bytes, headers: Mapping[str, str]) -> PaymentEvent:
        check_signature(body, headers.get(SIGNATURE_HEADER), self._webhook_secret, self._clock())
        try:
            event = json.loads(body)
            event_id, event_type, content = str(event["id"]), str(event["type"]), event["data"]["object"]
            subscription_id = payment_id = checkout_id = dispute_id = None
            if event_type.startswith("customer.subscription."):
                subscription_id = str(content["id"])
            elif event_type.startswith("checkout.session.") and content.get("subscription"):
                subscription_id = str(content["subscription"])
            elif event_type.startswith(PAYMENT_EVENTS) and content.get("payment_intent"):
                payment_id = str(content["payment_intent"])
            if event_type.startswith("checkout.session."):
                checkout_id = str(content["id"])
            elif event_type.startswith("charge.dispute."):
                dispute_id = str(content["id"])
        except (ValueError, KeyError, TypeError, AttributeError):
            raise InvalidWebhookError() from None
        return PaymentEvent(event_id, event_type, subscription_id, payment_id, checkout_id, dispute_id)

    async def _open_checkout(self, form: Form, workspace_id: UUID) -> Checkout:
        pages = {
            "success_url": link_to_workspace(self._page_url, workspace_id, payment="success"),
            "cancel_url": link_to_workspace(self._page_url, workspace_id, payment="cancelled"),
        }
        created = await self._post("/checkout/sessions", {**form, **pages}, idempotency_key=str(uuid4()))
        return Checkout(str(created["id"]), str(created["url"]))

    async def _list(self, path: str, params: Form) -> AsyncIterator[dict[str, Any]]:
        params = {**params, "limit": str(PAGE_SIZE)}
        while True:
            page = await self._read(await self._send("GET", path, params=params))
            for item in page["data"]:
                yield item
            if not page["has_more"]:
                return
            params["starting_after"] = page["data"][-1]["id"]

    async def _get(self, path: str, params: Form | None = None) -> dict[str, Any] | None:
        response = await self._send("GET", path, params=params)
        return None if response.status_code == httpx.codes.NOT_FOUND else await self._read(response)

    async def _post(self, path: str, form: Form, *, idempotency_key: str | None = None) -> dict[str, Any]:
        headers = {"Idempotency-Key": idempotency_key} if idempotency_key else {}
        return await self._read(await self._send("POST", path, data=form, headers=headers))

    async def _send(self, method: str, path: str, **options: Any) -> httpx.Response:
        try:
            return await self._client.request(method, path, **options)
        except httpx.HTTPError as error:
            logger.warning("Stripe is unavailable error=%s", type(error).__name__)
            raise PaymentProviderError() from None

    async def _read(self, response: httpx.Response) -> dict[str, Any]:
        try:
            content = response.json()
        except ValueError:
            content = {}
        if not response.is_success or not isinstance(content, dict):
            # The message of Stripe can quote the request, so only its code is logged.
            error = content.get("error") if isinstance(content, dict) else None
            code = error.get("code") if isinstance(error, dict) else None
            logger.warning("Stripe refused a request status=%s code=%s", response.status_code, code)
            raise PaymentProviderError()
        return content

    def _to_subscription(self, found: dict[str, Any]) -> ProviderSubscription:
        [item, *_] = found["items"]["data"]
        period_end = _to_time(item["current_period_end"])
        reason = (found.get("cancellation_details") or {}).get("reason")
        cancels_at = found.get("cancel_at")
        pending = found.get("pending_update") or {}
        [pending_item, *_] = pending.get("subscription_items") or [{}]
        return ProviderSubscription(
            id=found["id"],
            customer_id=found["customer"],
            workspace_id=_to_workspace_id(found["metadata"].get("workspace_id")),
            plan=self._to_plan(item["price"]["id"], found["metadata"].get("plan")),
            seats=item.get("quantity") or 1,
            status=STATUSES[found["status"]],
            started_at=_to_time(found["billing_cycle_anchor"]),
            paid_period_end=period_end,
            cancels_at=_to_time(cancels_at) if cancels_at else period_end if found["cancel_at_period_end"] else None,
            ended_at=_to_time(found["ended_at"]) if found.get("ended_at") else None,
            ended_unpaid=found["status"] == "canceled" and reason == "payment_failed",
            pending_seats=pending_item.get("quantity"),
            pending_until=_to_time(pending["expires_at"]) if pending else None,
        )

    def _to_plan(self, price_id: str, name: str | None) -> Plan | None:
        """The metadata names the plan of a customer who pays an old price that is no longer configured."""
        by_price = next((plan for plan, price in self._prices.items() if price.price_id == price_id), None)
        return by_price or (Plan(name) if name in (Plan.PRO, Plan.TEAM) else None)


def create_stripe_client(secret_key: str) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        base_url=API_URL, headers={"Authorization": f"Bearer {secret_key}", "Stripe-Version": API_VERSION}, timeout=10
    )


def _is_for_pack(payment: dict[str, Any]) -> bool:
    metadata = payment["metadata"]
    return bool(_to_workspace_id(metadata.get("workspace_id")) and metadata.get("pack_interviews"))


def _path(subscription_id: str) -> str:
    return f"/subscriptions/{subscription_id}"


def _to_time(timestamp: int) -> datetime:
    return datetime.fromtimestamp(timestamp, UTC)


def _to_workspace_id(value: str | None) -> UUID | None:
    try:
        return UUID(value) if value else None
    except ValueError:
        return None
