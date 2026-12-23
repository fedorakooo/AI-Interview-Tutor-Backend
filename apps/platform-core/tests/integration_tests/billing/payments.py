"""Steps and fixtures of the customers who pay online, shared by the tests of the plans and of the packs."""

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

import httpx
import pytest
import pytest_asyncio

from platform_core.billing.adapters.payment_lock import PaymentLock
from platform_core.billing.adapters.payment_providers.local import LocalPaymentProvider, Webhook
from platform_core.billing.application.payment_checks import CheckPayments, StopPaymentsOfClosedWorkspaces
from platform_core.billing.application.payment_events import HandlePaymentEvent
from platform_core.billing.application.payments import PaymentTools
from platform_core.billing.domain.plans import Plan
from platform_core.config import PackSettings, PaymentSettings, Settings
from tests.integration_tests.billing.conftest import Billing, Usage
from tests.integration_tests.identity.conftest import Session


@dataclass
class Payments:
    """The routes work with the real time, and ``send`` with the clock that the test moves."""

    billing: Billing
    usage: Usage
    provider: LocalPaymentProvider
    tools: PaymentTools = field(init=False)

    def __post_init__(self) -> None:
        self.provider.clock = self.usage.clock
        self.lock = PaymentLock(self.usage.session_factory)
        self.tools = PaymentTools(
            self.usage.unit_of_work, self.lock, self.provider, {}, {}, self.usage.limits, self.usage.clock
        )
        self.check = CheckPayments(self.tools)
        self.stop_payments = StopPaymentsOfClosedWorkspaces(self.tools)

    async def request(self, by: Session, method: str, workspace_id: str, path: str, **options: Any) -> httpx.Response:
        return await by.request(method, f"/workspaces/{workspace_id}/billing{path}", **options)

    async def checkout(self, workspace_id: str, by: Session, plan: str = "pro", seats: int | None = None) -> str:
        """Open a payment page and return its id."""
        body = {"plan": plan, "seats": seats}
        response = await self.request(by, "POST", workspace_id, "/checkout", json=body)
        assert response.status_code == 201, response.text
        return str(response.json()["url"]).split("?checkout=")[1]

    async def deliver(self, webhook: Webhook) -> httpx.Response:
        """Send the message to the route, like the provider does."""
        client = self.billing.identity.client
        return await client.post("/api/v1/billing/webhook", content=webhook.body, headers=webhook.headers)

    async def send(self, webhook: Webhook) -> None:
        await HandlePaymentEvent(self.tools)(webhook.body, webhook.headers)

    async def buy(self, workspace_id: str, by: Session, plan: str = "pro", seats: int | None = None) -> str:
        """Pay for a plan and return the subscription."""
        checkout_id = await self.checkout(workspace_id, by, plan, seats)
        await self.send(self.provider.pay_checkout(checkout_id))
        subscription_id = self.provider.checkouts[checkout_id].subscription_id
        assert subscription_id is not None
        return subscription_id

    async def pack_checkout(self, workspace_id: str, by: Session, code: str = "small") -> str:
        response = await self.request(by, "POST", workspace_id, "/packs/checkout", json={"code": code})
        assert response.status_code == 201, response.text
        return str(response.json()["url"]).split("?checkout=")[1]

    async def buy_pack(self, workspace_id: str, by: Session, code: str = "small") -> str:
        """Pay for a pack and return the payment."""
        payment_id = self.provider.pay_pack(await self.pack_checkout(workspace_id, by, code))
        await self.send(self.provider.report_pack(payment_id))
        return payment_id

    async def packs(self, workspace_id: str, by: Session) -> list[tuple[int, int, int, int]]:
        """Return the paid, used, reserved and left interviews of every pack, from the nearest end."""
        found = (await self.usage.entitlements(workspace_id, by)).packs
        return [(item.interviews - item.refunded, item.used, item.reserved, item.available) for item in found]

    async def plan(self, workspace_id: str, by: Session) -> tuple[Plan | None, bool, int | None]:
        found = await self.usage.entitlements(workspace_id, by)
        return found.subscription.plan, found.is_in_force, found.subscription.seats

    async def issues(self) -> list[tuple[str, str, dict[str, Any], bool]]:
        rows = await self.billing.identity.query("SELECT * FROM payment_issues ORDER BY created_at, external_id")
        return [(row.kind, row.external_id, row.details, row.resolved_at is None) for row in rows]

    async def paid_rows(self, workspace_id: str) -> list[Any]:
        return await self.billing.identity.query(
            "SELECT * FROM paid_subscriptions WHERE workspace_id = :id ORDER BY id", id=UUID(workspace_id)
        )


@pytest.fixture
def settings(settings: Settings) -> Settings:
    payments = PaymentSettings(
        provider="local",
        currency="usd",
        pro_price_id="price_pro",
        pro_price_amount=100,
        team_seat_price_id="price_seat",
        team_seat_price_amount=200,
        packs=(
            PackSettings(code="small", interviews=3, valid_days=30, price_id="price_small", amount=300),
            PackSettings(code="large", interviews=10, valid_days=90, price_id="price_large", amount=900),
        ),
    )
    return settings.model_copy(update={"payments": payments, "debug": True})


def provider_of(billing: Billing) -> LocalPaymentProvider:
    transport: Any = billing.identity.client._transport
    provider = transport.app.state.container.billing.payment_provider
    assert isinstance(provider, LocalPaymentProvider)
    return provider


@pytest_asyncio.fixture
async def payments(billing: Billing, usage: Usage) -> AsyncIterator[Payments]:
    yield Payments(billing, usage, provider_of(billing))
    # Nothing refers to a deleted workspace from these tables, so the common cleanup does not reach them.
    await billing.identity.query(
        "TRUNCATE payment_events, payment_issues, payment_checkouts, paid_subscriptions, subscriptions CASCADE"
    )
