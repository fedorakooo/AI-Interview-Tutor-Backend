from collections.abc import Collection
from datetime import datetime
from uuid import UUID

from sqlalchemy import ColumnElement, delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from platform_core.billing.adapters.payment_models import (
    PaidSubscriptionORM,
    PaymentCheckoutORM,
    PaymentCustomerORM,
    PaymentEventORM,
    PaymentIssueORM,
)
from platform_core.billing.application.payment_interfaces import IPaymentIssueRepository, IPaymentRepository
from platform_core.billing.domain.payments import (
    CheckoutKind,
    PaidSubscription,
    PaymentCheckout,
    PaymentCustomer,
    PaymentEvent,
    PaymentIssue,
    PaymentIssueKind,
    PaymentStatus,
)
from platform_core.billing.domain.plans import Plan

# The rows change while a transaction waits for the lock of the workspace, so an old copy of the session is no use.
FRESH = {"populate_existing": True}


class PaymentRepository(IPaymentRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add_event(self, event: PaymentEvent) -> bool:
        added = await self._session.scalar(
            insert(PaymentEventORM)
            .values(id=event.id, type=event.type)
            .on_conflict_do_nothing()
            .returning(PaymentEventORM.id)
        )
        return added is not None

    async def is_processed(self, event_id: str) -> bool:
        return await self._session.get(PaymentEventORM, event_id) is not None

    async def get_customer(self, workspace_id: UUID) -> PaymentCustomer | None:
        row = await self._session.get(PaymentCustomerORM, workspace_id, populate_existing=True)
        return PaymentCustomer(row.workspace_id, row.customer_id) if row else None

    async def find_workspace(self, customer_id: str) -> UUID | None:
        customers = select(PaymentCustomerORM.workspace_id).where(PaymentCustomerORM.customer_id == customer_id)
        paid = select(PaidSubscriptionORM.workspace_id).where(PaidSubscriptionORM.customer_id == customer_id)
        return await self._session.scalar(customers.limit(1)) or await self._session.scalar(paid.limit(1))

    async def save_customer(self, customer: PaymentCustomer) -> None:
        await self._session.execute(
            insert(PaymentCustomerORM)
            .values(workspace_id=customer.workspace_id, customer_id=customer.customer_id)
            .on_conflict_do_nothing(index_elements=[PaymentCustomerORM.workspace_id])
        )

    async def add_checkout(self, checkout: PaymentCheckout) -> None:
        self._session.add(
            PaymentCheckoutORM(
                id=checkout.id,
                workspace_id=checkout.workspace_id,
                kind=checkout.kind,
                created_at=checkout.created_at,
            )
        )
        await self._session.flush()

    async def find_checkouts(self) -> list[PaymentCheckout]:
        return await self._find_checkouts()

    async def find_plan_checkouts(self, workspace_id: UUID) -> list[PaymentCheckout]:
        return await self._find_checkouts(
            PaymentCheckoutORM.workspace_id == workspace_id, PaymentCheckoutORM.kind == CheckoutKind.PLAN
        )

    async def delete_checkout(self, checkout_id: str) -> None:
        await self._session.execute(delete(PaymentCheckoutORM).where(PaymentCheckoutORM.id == checkout_id))

    async def get(self, subscription_id: str) -> PaidSubscription | None:
        row = await self._session.get(PaidSubscriptionORM, subscription_id, populate_existing=True)
        return _to_subscription(row) if row else None

    async def find_by_workspace(self, workspace_id: UUID) -> list[PaidSubscription]:
        return await self._find(PaidSubscriptionORM.workspace_id == workspace_id)

    async def find_not_ended(self) -> list[PaidSubscription]:
        return await self._find(PaidSubscriptionORM.status.not_in([PaymentStatus.ENDED, PaymentStatus.EXPIRED]))

    async def find_all(self) -> list[PaidSubscription]:
        return await self._find()

    async def save(self, subscription: PaidSubscription) -> None:
        values = {
            "customer_id": subscription.customer_id,
            "workspace_id": subscription.workspace_id,
            "plan": subscription.plan,
            "seats": subscription.seats,
            "status": subscription.status,
            "started_at": subscription.started_at,
            "paid_period_end": subscription.paid_period_end,
            "cancels_at": subscription.cancels_at,
            "ended_at": subscription.ended_at,
            "ended_unpaid": subscription.ended_unpaid,
            "overdue_since": subscription.overdue_since,
            "pending_seats": subscription.pending_seats,
            "pending_until": subscription.pending_until,
        }
        await self._session.execute(
            insert(PaidSubscriptionORM)
            .values(id=subscription.id, **values)
            .on_conflict_do_update(index_elements=[PaidSubscriptionORM.id], set_={**values, "updated_at": func.now()})
        )

    async def _find_checkouts(self, *conditions: ColumnElement[bool]) -> list[PaymentCheckout]:
        query = select(PaymentCheckoutORM).where(*conditions).order_by(PaymentCheckoutORM.created_at)
        return [
            PaymentCheckout(row.id, row.workspace_id, CheckoutKind(row.kind), row.created_at)
            for row in await self._session.scalars(query)
        ]

    async def _find(self, *conditions: ColumnElement[bool]) -> list[PaidSubscription]:
        rows = await self._session.scalars(
            select(PaidSubscriptionORM)
            .where(*conditions)
            .order_by(PaidSubscriptionORM.started_at, PaidSubscriptionORM.id),
            execution_options=FRESH,
        )
        return [_to_subscription(row) for row in rows]


class PaymentIssueRepository(IPaymentIssueRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def report(self, issue: PaymentIssue) -> None:
        await self._session.execute(
            insert(PaymentIssueORM)
            .values(
                id=issue.id,
                kind=issue.kind,
                external_id=issue.external_id,
                workspace_id=issue.workspace_id,
                details=issue.details,
                created_at=issue.created_at,
            )
            .on_conflict_do_update(
                index_elements=[PaymentIssueORM.kind, PaymentIssueORM.external_id],
                index_where=PaymentIssueORM.resolved_at.is_(None),
                set_={"details": issue.details},
            )
        )

    async def find(self, *, is_open: bool | None, limit: int, offset: int) -> tuple[list[PaymentIssue], int]:
        conditions: list[ColumnElement[bool]] = []
        if is_open is not None:
            conditions.append(PaymentIssueORM.resolved_at.is_(None) == is_open)
        total = await self._session.scalar(select(func.count()).select_from(PaymentIssueORM).where(*conditions))
        rows = await self._session.scalars(
            select(PaymentIssueORM)
            .where(*conditions)
            .order_by(PaymentIssueORM.created_at, PaymentIssueORM.id)
            .offset(offset)
            .limit(limit)
        )
        return [_to_issue(row) for row in rows], total or 0

    async def get(self, issue_id: UUID) -> PaymentIssue | None:
        row = await self._session.get(PaymentIssueORM, issue_id, with_for_update=True)
        return _to_issue(row) if row else None

    async def resolve(self, issue_id: UUID, user_id: UUID, now: datetime) -> None:
        await self._session.execute(
            update(PaymentIssueORM).where(PaymentIssueORM.id == issue_id).values(resolved_at=now, resolved_by=user_id),
            execution_options={"synchronize_session": False},
        )

    async def find_last(self, kind: PaymentIssueKind, external_id: str) -> PaymentIssue | None:
        query = (
            select(PaymentIssueORM)
            .where(PaymentIssueORM.kind == kind, PaymentIssueORM.external_id == external_id)
            .order_by(PaymentIssueORM.created_at.desc())
            .limit(1)
        )
        row = await self._session.scalar(query)
        return _to_issue(row) if row else None

    async def find_open_ids(self, kind: PaymentIssueKind) -> set[str]:
        query = select(PaymentIssueORM.external_id).where(
            PaymentIssueORM.kind == kind, PaymentIssueORM.resolved_at.is_(None)
        )
        return set(await self._session.scalars(query))

    async def resolve_fixed(self, kind: PaymentIssueKind, external_ids: Collection[str], now: datetime) -> None:
        await self._session.execute(
            update(PaymentIssueORM)
            .where(
                PaymentIssueORM.kind == kind,
                PaymentIssueORM.resolved_at.is_(None),
                PaymentIssueORM.external_id.in_(external_ids),
            )
            .values(resolved_at=now),
            execution_options={"synchronize_session": False},
        )


def _to_subscription(row: PaidSubscriptionORM) -> PaidSubscription:
    return PaidSubscription(
        id=row.id,
        customer_id=row.customer_id,
        workspace_id=row.workspace_id,
        plan=Plan(row.plan),
        seats=row.seats,
        status=PaymentStatus(row.status),
        started_at=row.started_at,
        paid_period_end=row.paid_period_end,
        cancels_at=row.cancels_at,
        ended_at=row.ended_at,
        ended_unpaid=row.ended_unpaid,
        overdue_since=row.overdue_since,
        pending_seats=row.pending_seats,
        pending_until=row.pending_until,
    )


def _to_issue(row: PaymentIssueORM) -> PaymentIssue:
    return PaymentIssue(
        id=row.id,
        kind=PaymentIssueKind(row.kind),
        external_id=row.external_id,
        workspace_id=row.workspace_id,
        details=row.details,
        created_at=row.created_at,
        resolved_at=row.resolved_at,
        resolved_by=row.resolved_by,
    )
