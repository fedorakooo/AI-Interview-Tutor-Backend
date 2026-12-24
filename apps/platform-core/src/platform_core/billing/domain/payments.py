"""Subscriptions that customers pay for online. The payment provider owns them, and Billing keeps a copy."""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

from platform_core.billing.domain.plans import Plan

GRACE_PERIOD = timedelta(days=7)


class PaymentStatus(StrEnum):
    # The first payment has not succeeded, so the plan has not started.
    PENDING = "pending"
    ACTIVE = "active"
    PAST_DUE = "past_due"
    ENDED = "ended"
    # The first payment never succeeded, and it is too late for it.
    EXPIRED = "expired"


@dataclass(frozen=True)
class ProviderSubscription:
    """The state of a subscription at the provider.

    ``workspace_id`` and ``plan`` are empty when the provider holds a subscription that Core did not create.
    ``started_at`` is the date from which the provider counts the paid months. ``pending_seats`` replace ``seats``
    when the customer pays for them before ``pending_until``.
    """

    id: str
    customer_id: str
    workspace_id: UUID | None
    plan: Plan | None
    seats: int
    status: PaymentStatus
    started_at: datetime
    paid_period_end: datetime
    cancels_at: datetime | None = None
    ended_at: datetime | None = None
    ended_unpaid: bool = False
    pending_seats: int | None = None
    pending_until: datetime | None = None


@dataclass(frozen=True)
class PaidSubscription:
    """The stored copy. ``overdue_since`` is the moment when Core first learned about the failed payment."""

    id: str
    customer_id: str
    workspace_id: UUID
    plan: Plan
    seats: int
    status: PaymentStatus
    started_at: datetime
    paid_period_end: datetime
    cancels_at: datetime | None
    ended_at: datetime | None
    ended_unpaid: bool
    overdue_since: datetime | None
    pending_seats: int | None = None
    pending_until: datetime | None = None

    @classmethod
    def copy(
        cls,
        found: ProviderSubscription,
        workspace_id: UUID,
        plan: Plan,
        known: "PaidSubscription | None",
        now: datetime,
    ) -> "PaidSubscription":
        is_overdue = found.status == PaymentStatus.PAST_DUE or found.ended_unpaid
        return cls(
            id=found.id,
            customer_id=found.customer_id,
            workspace_id=workspace_id,
            plan=plan,
            seats=found.seats if plan == Plan.TEAM else 1,
            status=found.status,
            started_at=found.started_at,
            paid_period_end=found.paid_period_end,
            cancels_at=found.cancels_at,
            ended_at=found.ended_at,
            ended_unpaid=found.ended_unpaid,
            overdue_since=((known and known.overdue_since) or now) if is_overdue else None,
            pending_seats=found.pending_seats,
            pending_until=found.pending_until,
        )

    @property
    def is_live(self) -> bool:
        """The provider still charges for it, or tries to."""
        return self.status in (PaymentStatus.ACTIVE, PaymentStatus.PAST_DUE)

    @property
    def was_paid(self) -> bool:
        return self.status in (PaymentStatus.ACTIVE, PaymentStatus.PAST_DUE, PaymentStatus.ENDED)

    @property
    def is_final(self) -> bool:
        return self.status in (PaymentStatus.ENDED, PaymentStatus.EXPIRED)

    @property
    def grace_until(self) -> datetime | None:
        return self.overdue_since + GRACE_PERIOD if self.overdue_since else None

    @property
    def plan_end(self) -> datetime:
        """The moment when the rights stop unless the provider reports something new.

        An active subscription has the grace period after the paid month too, because the renewal is reported only
        after that month has ended.
        """
        if self.grace_until:
            end = min(self.grace_until, self.cancels_at or self.grace_until)
        elif self.status == PaymentStatus.ENDED:
            end = self.ended_at or self.paid_period_end
        else:
            end = self.cancels_at or self.paid_period_end + GRACE_PERIOD
        return max(end, self.started_at + timedelta(seconds=1))


def choose_subscription(
    found: list[PaidSubscription], current_id: str | None, plan_start: datetime | None
) -> PaidSubscription | None:
    """Return the subscription that gives the plan, or None when the plan does not come from a payment.

    An ended one matters while nothing newer replaced it, even if its end is the first thing that Core learned.
    """
    ordered = sorted(found, key=lambda item: (item.started_at, item.id))
    live = [item for item in ordered if item.is_live]
    current = next((item for item in ordered if item.id == current_id), None)
    if live:
        return current if current in live else live[0]
    newer = [
        item
        for item in ordered
        if item.status == PaymentStatus.ENDED and (plan_start is None or item.started_at > plan_start)
    ]
    return newer[-1] if newer else current


@dataclass(frozen=True)
class PaymentEvent:
    """What a verified message of the provider is about. The state itself is always read from the provider."""

    id: str
    type: str
    subscription_id: str | None = None
    payment_id: str | None = None
    checkout_id: str | None = None
    dispute_id: str | None = None


class DisputeStatus(StrEnum):
    # The bank asks a question, and the money is still here.
    INQUIRY = "inquiry"
    # The money was taken back until the bank decides.
    OPEN = "open"
    LOST = "lost"
    # It was won, withdrawn or prevented.
    CLOSED = "closed"

    @property
    def takes_money(self) -> bool:
        return self in (DisputeStatus.OPEN, DisputeStatus.LOST)


@dataclass(frozen=True)
class PaymentDispute:
    """The bank of the customer contests a payment. Only a person can answer it, at the provider."""

    id: str
    payment_id: str | None
    customer_id: str | None
    status: DisputeStatus
    amount: int


@dataclass(frozen=True)
class PaymentCustomer:
    workspace_id: UUID
    customer_id: str


class CheckoutKind(StrEnum):
    PLAN = "plan"
    PACK = "pack"


@dataclass(frozen=True)
class PaymentCheckout:
    """A payment page that somebody can still pay. It must be closed together with its workspace."""

    id: str
    workspace_id: UUID
    kind: CheckoutKind
    created_at: datetime


class PaymentIssueKind(StrEnum):
    # The daily check found that the provider and Core disagree.
    SUBSCRIPTION_MISMATCH = "subscription_mismatch"
    # The workspace pays for more than one subscription.
    DUPLICATE_SUBSCRIPTION = "duplicate_subscription"
    # The provider reported a subscription whose plan Core does not know.
    UNKNOWN_PLAN = "unknown_plan"
    # The plan was paid after its workspace had been closed or deleted.
    SUBSCRIPTION_WITHOUT_WORKSPACE = "subscription_without_workspace"
    # The plan was paid while a plan of the platform team is in force, and that one stays.
    MANUAL_PLAN_CONFLICT = "manual_plan_conflict"
    # The paid plan is for the other kind of workspace, for example because of the settings of the provider.
    WRONG_PLAN = "wrong_plan"
    # The daily check found that a pack and its payment disagree.
    PACK_MISMATCH = "pack_mismatch"
    # A refund was larger than the unused rest of the pack.
    PACK_REFUND_SHORTFALL = "pack_refund_shortfall"
    # A pack was paid after its workspace had been closed.
    PACK_WITHOUT_WORKSPACE = "pack_without_workspace"
    # A payment for a plan or a pack is disputed, or the dispute was lost.
    PAYMENT_DISPUTE = "payment_dispute"
    # The payment for added seats failed, and the provider may have kept more seats than the customer agreed to.
    SEATS_NOT_RESTORED = "seats_not_restored"


@dataclass
class PaymentIssue:
    """Something that a person of the platform team has to look at. ``external_id`` is the object of the provider."""

    kind: PaymentIssueKind
    external_id: str
    workspace_id: UUID | None
    details: dict[str, Any]
    created_at: datetime
    resolved_at: datetime | None = None
    resolved_by: UUID | None = None
    id: UUID = field(default_factory=uuid4)
