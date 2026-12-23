"""What a customer does with the payments. Nothing here changes a plan: only an event of the provider does."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from uuid import UUID

from platform_core.billing.application.interfaces import IBillingUnitOfWork, IPaymentLock
from platform_core.billing.application.payment_interfaces import IPaymentProvider
from platform_core.billing.domain.errors import (
    NoPaidSubscriptionError,
    PaidOnlineError,
    PaymentInProgressError,
    PaymentOverdueError,
    PaymentsUnavailableError,
    PlanAlreadyActiveError,
    PlanTermsError,
    SeatsTakenError,
)
from platform_core.billing.domain.packs import PackOffer
from platform_core.billing.domain.payments import (
    CheckoutKind,
    PaidSubscription,
    PaymentCheckout,
    PaymentCustomer,
    PaymentStatus,
)
from platform_core.billing.domain.plans import Plan, PlanLimits, PlanPrice
from platform_core.billing.domain.subscription import Subscription, check_plan_is_available
from platform_core.platform.clock import Clock
from platform_core.workspaces.public import Permission, WorkspaceKind, count_seats, require_access


@dataclass(frozen=True)
class PlanOffer:
    plan: Plan
    price: PlanPrice
    interviews_per_month: int
    is_per_seat: bool


@dataclass(frozen=True)
class Offers:
    plans: list[PlanOffer]
    packs: list[PackOffer]


@dataclass(frozen=True)
class PaymentTools:
    """What every use case about payments needs. Without ``provider`` the online payments are off."""

    unit_of_work: Callable[[], IBillingUnitOfWork]
    lock: IPaymentLock
    provider: IPaymentProvider | None
    prices: Mapping[Plan, PlanPrice]
    packs: Mapping[str, PackOffer]
    limits: PlanLimits
    clock: Clock

    def get_provider(self) -> IPaymentProvider:
        if self.provider is None:
            raise PaymentsUnavailableError()
        return self.provider


class GetOffers:
    def __init__(self, tools: PaymentTools) -> None:
        self._tools = tools

    async def __call__(self, workspace_id: UUID, user_id: UUID) -> Offers:
        """Return nothing while the online payments are off."""
        async with self._tools.unit_of_work() as uow:
            access = await require_access(workspace_id, user_id, Permission.MANAGE_PAYMENTS, uow)
        if self._tools.provider is None:
            return Offers([], [])
        limits, is_organization = self._tools.limits, access.workspace.kind == WorkspaceKind.ORGANIZATION
        interviews = {Plan.PRO: limits.pro_interviews, Plan.TEAM: limits.team_interviews_per_seat}
        plans = [
            PlanOffer(plan, price, interviews[plan], is_per_seat=plan == Plan.TEAM)
            for plan, price in self._tools.prices.items()
            if plan.is_for_organizations == is_organization
        ]
        return Offers(plans, list(self._tools.packs.values()))


class StartPlanCheckout:
    """Opens the payment page of a plan and closes the previous one."""

    def __init__(self, tools: PaymentTools) -> None:
        self._tools = tools

    async def __call__(self, workspace_id: UUID, user_id: UUID, plan: Plan, seats: int | None) -> str:
        await check_payer(workspace_id, user_id, self._tools)
        provider = self._tools.get_provider()
        async with self._tools.lock.hold(workspace_id) as unit_of_work:
            async with unit_of_work() as uow:
                seats = await self._check(workspace_id, user_id, plan, seats, uow)
                customer = await uow.payments.get_customer(workspace_id)
            if customer is None:
                customer = PaymentCustomer(workspace_id, await provider.create_customer(workspace_id))
            await close_plan_checkout(workspace_id, provider, unit_of_work)
            checkout = await provider.open_plan_checkout(customer.customer_id, workspace_id, plan, seats)
            opened = PaymentCheckout(checkout.id, workspace_id, CheckoutKind.PLAN, self._tools.clock())
            await save_checkout(customer, opened, user_id, provider, unit_of_work)
        return checkout.url

    async def _check(
        self, workspace_id: UUID, user_id: UUID, plan: Plan, seats: int | None, uow: IBillingUnitOfWork
    ) -> int:
        access = await require_access(workspace_id, user_id, Permission.MANAGE_PAYMENTS, uow)
        check_plan_is_available(plan, is_organization=access.workspace.kind == WorkspaceKind.ORGANIZATION)
        if plan not in self._tools.prices:
            raise PaymentsUnavailableError()
        await check_not_paid_online(workspace_id, uow)
        if (await uow.subscriptions.get(workspace_id)).is_given_by_hand(self._tools.clock()):
            raise PlanAlreadyActiveError()
        return _check_seats(plan, seats, await count_seats(workspace_id, uow))


class OpenPaymentPortal:
    def __init__(self, tools: PaymentTools) -> None:
        self._tools = tools

    async def __call__(self, workspace_id: UUID, user_id: UUID) -> str:
        async with self._tools.unit_of_work() as uow:
            await require_access(workspace_id, user_id, Permission.MANAGE_PAYMENTS, uow)
            provider = self._tools.get_provider()
            customer = await uow.payments.get_customer(workspace_id)
        if customer is None:
            raise NoPaidSubscriptionError()
        return await provider.open_portal(customer.customer_id)


class ChangePaidSeats:
    """Added seats are paid at once. Removed ones are not refunded and cost nothing from the next month.

    The interviews of a removed seat stay until the end of the month, so taking such a seat back is free and adds
    nothing.
    """

    def __init__(self, tools: PaymentTools) -> None:
        self._tools = tools

    async def __call__(self, workspace_id: UUID, user_id: UUID, seats: int) -> None:
        await check_payer(workspace_id, user_id, self._tools)
        provider = self._tools.get_provider()
        async with self._tools.lock.hold(workspace_id) as unit_of_work:
            async with unit_of_work() as uow:
                await require_access(workspace_id, user_id, Permission.MANAGE_PAYMENTS, uow)
                subscription = await uow.subscriptions.get(workspace_id)
                paid = await _get_live(subscription, uow)
                if paid.plan != Plan.TEAM:
                    raise NoPaidSubscriptionError()
                if paid.status == PaymentStatus.PAST_DUE:
                    raise PaymentOverdueError()
                if seats < await count_seats(workspace_id, uow):
                    raise SeatsTakenError()
                covered = await self._count_covered_seats(subscription, uow)
            # The copy is older than the provider while an event is on its way.
            found = await provider.get_subscription(paid.id)
            current = found.seats if found else paid.seats
            covered = max(current, covered)
            if current < covered < seats:
                await provider.change_seats(paid.id, covered, charge=False)
            if seats != current:
                await provider.change_seats(paid.id, seats, charge=seats > covered)

    async def _count_covered_seats(self, subscription: Subscription, uow: IBillingUnitOfWork) -> int:
        """The most seats that were paid for in the current month."""
        current = subscription.current_period(self._tools.limits, self._tools.clock())
        period = await uow.usage_periods.find(current) if current else None
        if period is None or not subscription.interviews_per_seat:
            return 0
        return period.interview_limit // subscription.interviews_per_seat


class SetRenewal:
    """Cancels the subscription from the end of the paid month, or takes the cancellation back."""

    def __init__(self, tools: PaymentTools) -> None:
        self._tools = tools

    async def __call__(self, workspace_id: UUID, user_id: UUID, *, renews: bool) -> None:
        await check_payer(workspace_id, user_id, self._tools)
        provider = self._tools.get_provider()
        async with self._tools.lock.hold(workspace_id) as unit_of_work:
            async with unit_of_work() as uow:
                await require_access(workspace_id, user_id, Permission.MANAGE_PAYMENTS, uow)
                paid = await _get_live(await uow.subscriptions.get(workspace_id), uow)
            await provider.set_renewal(paid.id, renews=renews)


async def check_payer(workspace_id: UUID, user_id: UUID, tools: PaymentTools) -> None:
    """A stranger must neither learn whether the payments are on nor wait for the lock."""
    async with tools.unit_of_work() as uow:
        await require_access(workspace_id, user_id, Permission.MANAGE_PAYMENTS, uow)


async def save_checkout(
    customer: PaymentCustomer,
    checkout: PaymentCheckout,
    user_id: UUID,
    provider: IPaymentProvider,
    unit_of_work: Callable[[], IBillingUnitOfWork],
) -> None:
    """Nobody has the address of the page yet, so it is closed if the workspace was closed in the meantime."""
    try:
        async with unit_of_work() as uow:
            await require_access(customer.workspace_id, user_id, Permission.MANAGE_PAYMENTS, uow, for_update=True)
            await uow.payments.save_customer(customer)
            await uow.payments.add_checkout(checkout)
    except Exception:
        await provider.close_checkout(checkout.id)
        raise


async def check_not_paid_online(workspace_id: UUID, uow: IBillingUnitOfWork) -> None:
    if any(item.is_live for item in await uow.payments.find_by_workspace(workspace_id)):
        raise PaidOnlineError()


async def close_plan_checkout(
    workspace_id: UUID, provider: IPaymentProvider, unit_of_work: Callable[[], IBillingUnitOfWork]
) -> None:
    """Nobody can pay for a plan after this. Raises PaymentInProgressError if somebody already has.

    The caller holds the lock of the payments.
    """
    async with unit_of_work() as uow:
        checkouts = await uow.payments.find_plan_checkouts(workspace_id)
    for checkout in checkouts:
        bought_id = await provider.close_checkout(checkout.id)
        async with unit_of_work() as uow:
            bought = await uow.payments.get(bought_id) if bought_id else None
            if bought_id and (bought is None or not bought.is_final):
                raise PaymentInProgressError()
            await uow.payments.delete_checkout(checkout.id)


async def _get_live(subscription: Subscription, uow: IBillingUnitOfWork) -> PaidSubscription:
    found = await uow.payments.get(subscription.paid_subscription_id) if subscription.paid_subscription_id else None
    if found is None or not found.is_live:
        raise NoPaidSubscriptionError()
    return found


def _check_seats(plan: Plan, seats: int | None, taken: int) -> int:
    if plan != Plan.TEAM:
        if seats is not None:
            raise PlanTermsError(f"The number of seats of {plan} is fixed")
        return 1
    if seats is None:
        raise PlanTermsError(f"seats is required for {plan}")
    if seats < taken:
        raise SeatsTakenError()
    return seats
