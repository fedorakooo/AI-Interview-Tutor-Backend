"""A payment provider in the memory of the process, for tests and local development. It takes no money.

The identifiers are numbered, so the same steps give the same result. The methods after ``read_event`` play the part
of the customer and the bank, and each one returns the signed message that a real provider would send.
"""

import json
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

from platform_core.billing.adapters.payment_providers.signatures import SIGNATURE_HEADER, check_signature, sign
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
from platform_core.billing.domain.plans import Plan
from platform_core.billing.domain.usage_period import month_around
from platform_core.platform.clock import Clock
from platform_core.platform.links import link_to_workspace

WEBHOOK_SECRET = "local-webhook-secret"


@dataclass(frozen=True)
class Webhook:
    body: bytes
    headers: dict[str, str]


@dataclass
class PlanCheckout:
    customer_id: str
    workspace_id: UUID
    plan: Plan
    seats: int
    is_closed: bool = False
    subscription_id: str | None = None


@dataclass
class PackCheckout:
    workspace_id: UUID
    pack: PackOffer
    is_closed: bool = False
    payment_id: str | None = None


class LocalPaymentProvider(IPaymentProvider):
    def __init__(self, page_url: str, clock: Clock) -> None:
        self._page_url = page_url
        self._numbers: dict[str, int] = {}
        self._customers: dict[UUID, str] = {}
        self.clock = clock
        self.checkouts: dict[str, PlanCheckout] = {}
        self.pack_checkouts: dict[str, PackCheckout] = {}
        self.subscriptions: dict[str, ProviderSubscription] = {}
        self.pack_payments: dict[str, PackPayment] = {}
        self.disputes: dict[str, PaymentDispute] = {}
        # Every change of the seats: the subscription, the new number and whether it was charged.
        self.seat_changes: list[tuple[str, int, bool]] = []
        # What the bank answers when added seats are charged.
        self.seats_payment: Literal["paid", "waiting", "refused"] = "paid"

    async def create_customer(self, workspace_id: UUID) -> str:
        return self._customers.setdefault(workspace_id, self._next_id("cus"))

    async def open_plan_checkout(self, customer_id: str, workspace_id: UUID, plan: Plan, seats: int) -> Checkout:
        checkout_id = self._next_id("cs")
        self.checkouts[checkout_id] = PlanCheckout(customer_id, workspace_id, plan, seats)
        return Checkout(checkout_id, link_to_workspace(self._page_url, workspace_id, checkout=checkout_id))

    async def open_pack_checkout(self, customer_id: str, workspace_id: UUID, pack: PackOffer) -> Checkout:
        checkout_id = self._next_id("cs")
        self.pack_checkouts[checkout_id] = PackCheckout(workspace_id, pack)
        return Checkout(checkout_id, link_to_workspace(self._page_url, workspace_id, checkout=checkout_id))

    async def close_checkout(self, checkout_id: str) -> str | None:
        if checkout_id in self.pack_checkouts:
            self.pack_checkouts[checkout_id].is_closed = True
            return self.pack_checkouts[checkout_id].payment_id
        self.checkouts[checkout_id].is_closed = True
        return self.checkouts[checkout_id].subscription_id

    async def open_portal(self, customer_id: str, workspace_id: UUID) -> str:
        return link_to_workspace(self._page_url, workspace_id, portal=customer_id)

    async def change_seats(self, subscription_id: str, seats: int, *, charge: bool) -> SeatsChange:
        self.seat_changes.append((subscription_id, seats, charge))
        if charge and self.seats_payment == "refused":
            raise SeatsNotPaidError()
        if charge and self.seats_payment == "waiting":
            until = self.clock().replace(microsecond=0) + timedelta(hours=23)
            changed = self._change(subscription_id, pending_seats=seats, pending_until=until)
            return SeatsChange(changed, f"{self._page_url}?invoice={subscription_id}")
        return SeatsChange(self._change(subscription_id, seats=seats, pending_seats=None, pending_until=None))

    async def set_renewal(self, subscription_id: str, *, renews: bool) -> None:
        end = self._get(subscription_id).paid_period_end
        self._change(subscription_id, cancels_at=None if renews else end)

    async def end_now(self, subscription_id: str) -> ProviderSubscription:
        return self._change(subscription_id, status=PaymentStatus.ENDED, ended_at=self.clock())

    async def get_subscription(self, subscription_id: str) -> ProviderSubscription | None:
        return self.subscriptions.get(subscription_id)

    async def list_subscriptions(self) -> AsyncIterator[ProviderSubscription]:
        for item in list(self.subscriptions.values()):
            yield item

    async def get_pack_payment(self, payment_id: str) -> PackPayment | None:
        return self.pack_payments.get(payment_id)

    async def list_pack_payments(self, since: datetime) -> AsyncIterator[str]:
        for item in list(self.pack_payments.values()):
            if item.paid_at >= since:
                yield item.id

    async def get_dispute(self, dispute_id: str) -> PaymentDispute | None:
        return self.disputes.get(dispute_id)

    def read_event(self, body: bytes, headers: Mapping[str, str]) -> PaymentEvent:
        check_signature(body, headers.get(SIGNATURE_HEADER), WEBHOOK_SECRET, self.clock())
        try:
            return PaymentEvent(**json.loads(body))
        except (ValueError, TypeError):
            raise InvalidWebhookError() from None

    def pay_checkout(self, checkout_id: str) -> Webhook:
        checkout = self.checkouts[checkout_id]
        if checkout.is_closed or checkout.subscription_id:
            raise PaymentProviderError()
        now = self.clock().replace(microsecond=0)
        checkout.subscription_id = self._next_id("sub")
        self.subscriptions[checkout.subscription_id] = ProviderSubscription(
            id=checkout.subscription_id,
            customer_id=checkout.customer_id,
            workspace_id=checkout.workspace_id,
            plan=checkout.plan,
            seats=checkout.seats,
            status=PaymentStatus.ACTIVE,
            started_at=now,
            paid_period_end=month_around(now, now)[1],
        )
        return self.report(checkout.subscription_id)

    def pay_pack(self, checkout_id: str) -> str:
        """Pay for a pack and return the payment."""
        checkout = self.pack_checkouts[checkout_id]
        if checkout.is_closed or checkout.payment_id:
            raise PaymentProviderError()
        checkout.payment_id = payment_id = self._next_id("pi")
        pack = checkout.pack
        self.pack_payments[payment_id] = PackPayment(
            id=payment_id,
            workspace_id=checkout.workspace_id,
            interviews=pack.interviews,
            valid_days=pack.valid_days,
            is_paid=True,
            paid_at=self.clock().replace(microsecond=0),
            amount=pack.price.amount,
            refunded_amount=0,
        )
        return payment_id

    def refund_pack(self, payment_id: str, amount: int) -> Webhook:
        """Return this part of the price. A negative number takes a failed refund back."""
        payment = self.pack_payments[payment_id]
        self.pack_payments[payment_id] = replace(payment, refunded_amount=payment.refunded_amount + amount)
        return self.report_pack(payment_id)

    def dispute(self, payment_id: str, status: DisputeStatus, amount: int, customer_id: str | None = None) -> Webhook:
        """Contest a payment, or change the status of its dispute. Without a pack, it is a payment for a plan."""
        dispute = PaymentDispute(f"du_{payment_id}", payment_id, customer_id, status, amount)
        self.disputes[dispute.id] = dispute
        if payment_id in self.pack_payments:
            disputed = amount if status.takes_money else 0
            self.pack_payments[payment_id] = replace(self.pack_payments[payment_id], disputed_amount=disputed)
        return self._sign({"type": "dispute.changed", "payment_id": payment_id, "dispute_id": dispute.id})

    def pay_seats(self, subscription_id: str) -> Webhook:
        """Pay for the added seats that wait for it."""
        seats = self._get(subscription_id).pending_seats
        if seats is None:
            raise PaymentProviderError()
        self._change(subscription_id, seats=seats, pending_seats=None, pending_until=None)
        return self.report(subscription_id)

    def renew(self, subscription_id: str) -> Webhook:
        """Charge for the month that contains the current time. It also pays an overdue month."""
        _, end = month_around(self._get(subscription_id).started_at, self.clock())
        self._change(subscription_id, status=PaymentStatus.ACTIVE, paid_period_end=end)
        return self.report(subscription_id)

    def fail_renewal(self, subscription_id: str) -> Webhook:
        """The new month has started, but its payment failed."""
        _, end = month_around(self._get(subscription_id).started_at, self.clock())
        self._change(subscription_id, status=PaymentStatus.PAST_DUE, paid_period_end=end)
        return self.report(subscription_id)

    def end(self, subscription_id: str, *, unpaid: bool = False) -> Webhook:
        self._change(subscription_id, status=PaymentStatus.ENDED, ended_at=self.clock(), ended_unpaid=unpaid)
        return self.report(subscription_id)

    def report(self, subscription_id: str) -> Webhook:
        """Return a new message about the current state."""
        return self._sign({"type": "subscription.changed", "subscription_id": subscription_id})

    def report_pack(self, payment_id: str) -> Webhook:
        checkouts = [key for key, item in self.pack_checkouts.items() if item.payment_id == payment_id]
        return self._sign({"type": "payment.changed", "payment_id": payment_id, "checkout_id": checkouts[0]})

    def _sign(self, event: dict[str, str]) -> Webhook:
        body = json.dumps({"id": self._next_id("evt"), **event}).encode()
        return Webhook(body, {SIGNATURE_HEADER: sign(body, WEBHOOK_SECRET, self.clock())})

    def _get(self, subscription_id: str) -> ProviderSubscription:
        if subscription_id not in self.subscriptions:
            raise PaymentProviderError()
        return self.subscriptions[subscription_id]

    def _change(
        self, subscription_id: str, **changes: PaymentStatus | datetime | int | bool | None
    ) -> ProviderSubscription:
        changed = replace(self._get(subscription_id), **changes)  # type: ignore[arg-type]
        self.subscriptions[subscription_id] = changed
        return changed

    def _next_id(self, prefix: str) -> str:
        self._numbers[prefix] = self._numbers.get(prefix, 0) + 1
        return f"{prefix}_local_{self._numbers[prefix]}"
