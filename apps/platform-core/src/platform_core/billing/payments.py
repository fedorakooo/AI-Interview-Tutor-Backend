"""Wires the online payments by hand."""

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass

import httpx
from fastapi import APIRouter
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from platform_core.billing.adapters.payment_lock import PaymentLock
from platform_core.billing.adapters.payment_providers.local import LocalPaymentProvider
from platform_core.billing.adapters.payment_providers.stripe import StripePaymentProvider, create_stripe_client
from platform_core.billing.adapters.unit_of_work import BillingUnitOfWork
from platform_core.billing.api.payment_routes import (
    create_payment_admin_router,
    create_payment_router,
    create_payment_webhook_router,
)
from platform_core.billing.application.packs import StartPackCheckout
from platform_core.billing.application.payment_checks import (
    CheckPayments,
    ListPaymentIssues,
    ResolvePaymentIssue,
    StopPaymentsOfClosedWorkspaces,
)
from platform_core.billing.application.payment_events import HandlePaymentEvent
from platform_core.billing.application.payment_interfaces import IPaymentProvider
from platform_core.billing.application.payments import (
    CancelPendingSeats,
    ChangePaidSeats,
    GetOffers,
    OpenPaymentPortal,
    PaymentTools,
    SetRenewal,
    StartPlanCheckout,
)
from platform_core.billing.domain.packs import PackOffer
from platform_core.billing.domain.plans import Plan, PlanLimits, PlanPrice
from platform_core.config import PaymentSettings, Settings
from platform_core.platform.background import BackgroundTask
from platform_core.platform.clock import Clock


@dataclass(frozen=True)
class Payments:
    tools: PaymentTools
    routers: Sequence[APIRouter]
    background_tasks: Sequence[BackgroundTask]
    close: Callable[[], Awaitable[None]]


def build_payments(
    settings: Settings, session_factory: async_sessionmaker[AsyncSession], limits: PlanLimits, clock: Clock
) -> Payments:
    def unit_of_work() -> BillingUnitOfWork:
        return BillingUnitOfWork(session_factory)

    prices = _read_prices(settings.payments)
    client: httpx.AsyncClient | None = None
    provider: IPaymentProvider | None = None
    page_url = settings.frontend.workspace_plan_url
    if settings.payments.provider == "stripe":
        client = create_stripe_client(settings.payments.stripe_secret_key.get_secret_value())
        webhook_secret = settings.payments.stripe_webhook_secret.get_secret_value()
        provider = StripePaymentProvider(client, webhook_secret, prices, page_url, clock)
    elif settings.payments.provider == "local":
        if not settings.debug:
            raise ValueError("PAYMENTS_PROVIDER=local takes no money, so it works only with DEBUG=true")
        provider = LocalPaymentProvider(page_url, clock)

    async def close() -> None:
        if client is not None:
            await client.aclose()

    tools = PaymentTools(
        unit_of_work, PaymentLock(session_factory), provider, prices, _read_packs(settings.payments), limits, clock
    )
    return Payments(
        tools=tools,
        routers=(
            create_payment_router(
                GetOffers(tools),
                StartPlanCheckout(tools),
                OpenPaymentPortal(tools),
                ChangePaidSeats(tools),
                CancelPendingSeats(tools),
                SetRenewal(tools),
                StartPackCheckout(tools),
            ),
            create_payment_webhook_router(HandlePaymentEvent(tools)),
            create_payment_admin_router(ListPaymentIssues(tools), ResolvePaymentIssue(tools)),
        ),
        background_tasks=(
            BackgroundTask(
                "payments of closed workspaces",
                StopPaymentsOfClosedWorkspaces(tools),
                60,
                max_failure_delay_seconds=600,
            ),
            BackgroundTask("payment check", CheckPayments(tools), 24 * 3600, max_failure_delay_seconds=600),
        ),
        close=close,
    )


def _read_prices(settings: PaymentSettings) -> dict[Plan, PlanPrice]:
    configured = {
        Plan.PRO: (settings.pro_price_id, settings.pro_price_amount),
        Plan.TEAM: (settings.team_seat_price_id, settings.team_seat_price_amount),
    }
    return {
        plan: PlanPrice(price_id, amount, settings.currency)
        for plan, (price_id, amount) in configured.items()
        if price_id and amount is not None
    }


def _read_packs(settings: PaymentSettings) -> dict[str, PackOffer]:
    return {
        item.code: PackOffer(
            item.code, item.interviews, item.valid_days, PlanPrice(item.price_id, item.amount, settings.currency)
        )
        for item in settings.packs
    }
