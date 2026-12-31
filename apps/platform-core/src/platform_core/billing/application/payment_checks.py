import logging
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import timedelta
from uuid import UUID

from platform_core.billing.application.interfaces import IBillingUnitOfWork
from platform_core.billing.application.packs import save_pack
from platform_core.billing.application.payment_events import save_subscription
from platform_core.billing.application.payment_interfaces import IPaymentProvider
from platform_core.billing.application.payments import PaymentTools
from platform_core.billing.domain.errors import PaymentBusyError, PaymentIssueNotFoundError, PaymentProviderError
from platform_core.billing.domain.payments import (
    CheckoutKind,
    PaidSubscription,
    PaymentCheckout,
    PaymentIssue,
    PaymentIssueKind,
    ProviderSubscription,
    choose_subscription,
)
from platform_core.workspaces.public import WorkspaceKind, WorkspaceStatus, get_workspaces

logger = logging.getLogger(__name__)

# Longer than the provider repeats a message that was not delivered.
PACK_CHECK_PERIOD = timedelta(days=30)
# A page of the provider lives for a day, so an older one cannot be paid.
CHECKOUT_LIFETIME = timedelta(days=2)


class StopPaymentsOfClosedWorkspaces:
    """Closes the payment pages and ends the subscriptions of the workspaces that were closed or deleted.

    It works after the transaction that closed the workspace, because the provider can be slow or unavailable. A page
    that was paid before is recorded as an issue, and nothing is refunded automatically.
    """

    def __init__(self, tools: PaymentTools) -> None:
        self._tools = tools

    async def __call__(self) -> bool:
        provider = self._tools.provider
        if provider is None:
            return False
        async with self._tools.unit_of_work() as uow:
            checkouts = await uow.payments.find_checkouts()
            open_ids = await _find_open_workspace_ids({item.workspace_id for item in checkouts}, uow)
        for checkout in checkouts:
            if checkout.workspace_id not in open_ids:
                with _skip_failure(checkout.id):
                    await self._close_checkout(checkout, provider)
            elif checkout.kind == CheckoutKind.PACK and checkout.created_at < self._tools.clock() - CHECKOUT_LIFETIME:
                async with self._tools.unit_of_work() as uow:
                    await uow.payments.delete_checkout(checkout.id)

        async with self._tools.unit_of_work() as uow:
            running = await uow.payments.find_not_ended()
            open_ids = await _find_open_workspace_ids({item.workspace_id for item in running}, uow)
        for item in running:
            if item.workspace_id not in open_ids:
                with _skip_failure(item.id):
                    await self._end_subscription(item, provider)
        return False

    async def _close_checkout(self, checkout: PaymentCheckout, provider: IPaymentProvider) -> None:
        async with self._tools.lock.hold(checkout.workspace_id) as unit_of_work:
            bought_id = await provider.close_checkout(checkout.id)
            subscription = payment = None
            if bought_id and checkout.kind == CheckoutKind.PLAN:
                subscription = await provider.get_subscription(bought_id)
            elif bought_id:
                payment = await provider.get_pack_payment(bought_id)
            async with unit_of_work() as uow:
                if subscription is not None:
                    await save_subscription(subscription, checkout.workspace_id, self._tools, uow)
                if payment is not None:
                    await save_pack(payment, self._tools, uow)
                await uow.payments.delete_checkout(checkout.id)

    async def _end_subscription(self, item: PaidSubscription, provider: IPaymentProvider) -> None:
        async with self._tools.lock.hold(item.workspace_id) as unit_of_work:
            ended = await provider.end_now(item.id)
            async with unit_of_work() as uow:
                copy = PaidSubscription.copy(ended, item.workspace_id, item.plan, item, self._tools.clock())
                await uow.payments.save(copy)


@contextmanager
def _skip_failure(external_id: str) -> Iterator[None]:
    """The others must not wait for this one. The next run tries it again."""
    try:
        yield
    except (PaymentProviderError, PaymentBusyError):
        logger.error("Could not stop the payments of a closed workspace external_id=%s", external_id)


@dataclass(frozen=True)
class SubscriptionMismatch:
    subscription_id: str
    workspace_id: UUID | None
    fields: tuple[str, ...]


class CheckPayments:
    """Compares the subscriptions of the provider with the copies and the plans. It reports and repairs nothing.

    An event can arrive between the reads, so every difference is checked once more before it is reported. An issue is
    closed by itself only when a later check compares the same object and finds no difference.
    """

    def __init__(self, tools: PaymentTools) -> None:
        self._tools = tools

    async def __call__(self) -> bool:
        if self._tools.provider is not None:
            await self.check_subscriptions(self._tools.provider)
            await self.check_packs(self._tools.provider)
        return False

    async def check_subscriptions(self, provider: IPaymentProvider) -> list[SubscriptionMismatch]:
        remote = {item.id: item async for item in provider.list_subscriptions()}
        async with self._tools.unit_of_work() as uow:
            copies = {item.id for item in await uow.payments.find_all()}
            reported = await uow.payment_issues.find_open_ids(PaymentIssueKind.SUBSCRIPTION_MISMATCH)
        compared = remote.keys() | copies | reported
        found = []
        for subscription_id in sorted(compared):
            if await self._compare_subscription(subscription_id, remote.get(subscription_id)) is None:
                continue
            fresh = await provider.get_subscription(subscription_id)
            if mismatch := await self._compare_subscription(subscription_id, fresh):
                found.append(mismatch)

        now = self._tools.clock()
        async with self._tools.unit_of_work() as uow:
            for item in found:
                logger.error("The payment provider and Core disagree %s", item)
                issue = PaymentIssue(
                    PaymentIssueKind.SUBSCRIPTION_MISMATCH,
                    item.subscription_id,
                    item.workspace_id,
                    {"fields": list(item.fields)},
                    now,
                )
                await uow.payment_issues.report(issue)
            fixed = compared - {item.subscription_id for item in found}
            await uow.payment_issues.resolve_fixed(PaymentIssueKind.SUBSCRIPTION_MISMATCH, fixed, now)
        return found

    async def check_packs(self, provider: IPaymentProvider) -> dict[str, list[str]]:
        """Return the differences of every payment that is recent, has a pack in use or was reported before."""
        now = self._tools.clock()
        payment_ids = {item async for item in provider.list_pack_payments(now - PACK_CHECK_PERIOD)}
        async with self._tools.unit_of_work() as uow:
            payment_ids.update(item.payment_id for item in await uow.packs.find_all_active(now))
            # An old payment must not close its issue only because it is no longer recent.
            payment_ids |= await uow.payment_issues.find_open_ids(PaymentIssueKind.PACK_MISMATCH)
        found = {}
        for payment_id in sorted(payment_ids):
            if await self._compare_pack(payment_id, provider) and (
                fields := await self._compare_pack(payment_id, provider)
            ):
                found[payment_id] = fields

        async with self._tools.unit_of_work() as uow:
            for payment_id, fields in found.items():
                logger.error("The payment provider and Core disagree payment_id=%s fields=%s", payment_id, fields)
                details = {"fields": fields}
                issue = PaymentIssue(PaymentIssueKind.PACK_MISMATCH, payment_id, None, details, now)
                await uow.payment_issues.report(issue)
            await uow.payment_issues.resolve_fixed(PaymentIssueKind.PACK_MISMATCH, payment_ids - found.keys(), now)
        return found

    async def _compare_pack(self, payment_id: str, provider: IPaymentProvider) -> list[str]:
        payment = await provider.get_pack_payment(payment_id)
        async with self._tools.unit_of_work() as uow:
            pack = await uow.packs.get_by_payment(payment_id)
            if payment is None or not payment.is_paid:
                return ["missing_at_provider"] if pack else []
            if pack is None:
                # The packs of a deleted workspace are deleted too.
                is_expected = await _find_open_workspace_ids({payment.workspace_id}, uow)
                return ["missing_in_core"] if is_expected else []
        differences = {
            "workspace_id": pack.workspace_id != payment.workspace_id,
            "interviews": pack.interviews != payment.interviews,
            "refunded": pack.refunded != payment.refunded_interviews,
        }
        return [name for name, differs in differences.items() if differs]

    async def _compare_subscription(
        self, subscription_id: str, remote: ProviderSubscription | None
    ) -> SubscriptionMismatch | None:
        async with self._tools.unit_of_work() as uow:
            copy = await uow.payments.get(subscription_id)
            if copy is None:
                is_ours = remote is not None and remote.workspace_id is not None
                if remote is None or not is_ours or not remote.status.is_live:
                    return None
                return SubscriptionMismatch(subscription_id, remote.workspace_id, ("missing_in_core",))
            fields = _compare_copy(copy, remote)
            fields += await self._compare_plan(copy, uow)
        return SubscriptionMismatch(subscription_id, copy.workspace_id, tuple(fields)) if fields else None

    async def _compare_plan(self, copy: PaidSubscription, uow: IBillingUnitOfWork) -> list[str]:
        """Check the plan of the workspace against the subscription that should give it."""
        if not await _find_open_workspace_ids({copy.workspace_id}, uow):
            return ["workspace_closed"] if copy.is_live else []
        plan = await uow.subscriptions.get(copy.workspace_id)
        every = await uow.payments.find_by_workspace(copy.workspace_id)
        chosen = choose_subscription(every, plan.paid_subscription_id, plan.period_start)
        if chosen is None or chosen.id != copy.id:
            return []
        [workspace] = (await get_workspaces({copy.workspace_id}, uow)).values()
        is_organization = workspace.kind == WorkspaceKind.ORGANIZATION
        if plan.is_given_by_hand(self._tools.clock()) or copy.plan.is_for_organizations != is_organization:
            return ["workspace_plan"] if copy.is_live else []
        expected = replace(plan)
        expected.follow_payment(copy, self._tools.limits, is_organization=is_organization)
        return [] if plan == expected else ["workspace_plan"]


class ListPaymentIssues:
    """For the platform team."""

    def __init__(self, tools: PaymentTools) -> None:
        self._tools = tools

    async def __call__(self, *, is_open: bool | None, page: int, limit: int) -> tuple[list[PaymentIssue], int]:
        async with self._tools.unit_of_work() as uow:
            return await uow.payment_issues.find(is_open=is_open, limit=limit, offset=(page - 1) * limit)


class ResolvePaymentIssue:
    """A repeated call changes nothing."""

    def __init__(self, tools: PaymentTools) -> None:
        self._tools = tools

    async def __call__(self, issue_id: UUID, *, actor_user_id: UUID) -> PaymentIssue:
        async with self._tools.unit_of_work() as uow:
            issue = await uow.payment_issues.get(issue_id)
            if issue is None:
                raise PaymentIssueNotFoundError()
            if issue.resolved_at is None:
                issue.resolved_at, issue.resolved_by = self._tools.clock(), actor_user_id
                await uow.payment_issues.resolve(issue_id, actor_user_id, issue.resolved_at)
                uow.audit.record(
                    "billing.payment_issue_resolved",
                    actor_user_id=actor_user_id,
                    target_type="payment_issue",
                    target_id=issue_id,
                    workspace_id=issue.workspace_id,
                    details={"kind": issue.kind},
                )
        return issue


def _compare_copy(copy: PaidSubscription, remote: ProviderSubscription | None) -> list[str]:
    if remote is None:
        return [] if copy.is_final else ["missing_at_provider"]
    expected = PaidSubscription.copy(remote, copy.workspace_id, remote.plan or copy.plan, copy, copy.started_at)
    names = (
        "customer_id",
        "plan",
        "seats",
        "status",
        "started_at",
        "paid_period_end",
        "cancels_at",
        "ended_at",
        "pending_seats",
    )
    return [name for name in names if getattr(copy, name) != getattr(expected, name)]


async def _find_open_workspace_ids(workspace_ids: set[UUID], uow: IBillingUnitOfWork) -> set[UUID]:
    found = await get_workspaces(workspace_ids, uow)
    return {item.id for item in found.values() if item.status == WorkspaceStatus.ACTIVE}
