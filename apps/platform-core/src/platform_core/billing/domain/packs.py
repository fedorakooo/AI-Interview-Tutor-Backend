"""Interviews that a workspace buys once, in addition to the interviews of its plan."""

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from platform_core.billing.domain.plans import PlanPrice


@dataclass(frozen=True)
class PackOffer:
    """``price`` is the price of the whole pack."""

    code: str
    interviews: int
    valid_days: int
    price: PlanPrice


@dataclass(frozen=True)
class PackPayment:
    """A payment for a pack as the provider knows it.

    The pack is described by what was sold, because the configuration can change before the payment is confirmed.
    """

    id: str
    workspace_id: UUID
    interviews: int
    valid_days: int
    is_paid: bool
    paid_at: datetime
    amount: int
    refunded_amount: int
    disputed_amount: int = 0

    @property
    def refunded_interviews(self) -> int:
        """A part of an interview that was refunded takes the whole interview.

        The money of an open or lost dispute is not here either, and it comes back when the dispute is won.
        """
        returned = self.refunded_amount + self.disputed_amount
        if returned >= self.amount:
            return self.interviews
        return -(-self.interviews * returned // self.amount)


@dataclass
class InterviewPack:
    """The counters can exceed ``interviews`` when used interviews are refunded, or when an interview is charged late.

    ``available`` is never negative. ``shortfall`` is the number of interviews that were given without a payment.
    """

    workspace_id: UUID
    payment_id: str
    interviews: int
    purchased_at: datetime
    expires_at: datetime
    refunded: int = 0
    used: int = 0
    reserved: int = 0
    id: UUID = field(default_factory=uuid4)

    @classmethod
    def buy(cls, payment: PackPayment) -> "InterviewPack":
        return cls(
            workspace_id=payment.workspace_id,
            payment_id=payment.id,
            interviews=payment.interviews,
            purchased_at=payment.paid_at,
            expires_at=payment.paid_at + timedelta(days=payment.valid_days),
        )

    @property
    def _left(self) -> int:
        return self.interviews - self.refunded - self.used - self.reserved

    @property
    def available(self) -> int:
        return max(0, self._left)

    @property
    def shortfall(self) -> int:
        return max(0, -self._left)


def choose_pack(packs: Iterable[InterviewPack], amount: int) -> InterviewPack | None:
    """Return the pack that expires first among those that have enough interviews."""
    enough = [item for item in packs if item.available >= amount]
    return min(enough, key=lambda item: (item.expires_at, item.purchased_at, item.id)) if enough else None
