from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from uuid import UUID, uuid4

from platform_core.billing.domain.usage_period import UsageChange


class ReservationStatus(StrEnum):
    RESERVED = "reserved"
    SETTLED = "settled"
    RELEASED = "released"
    REFUNDED = "refunded"


@dataclass
class Reservation:
    """Interviews that one operation holds in the period where it was created, or in a pack when ``pack_id`` is set.

    The messages about an interview come in any order and more than once, and every order gives the same result: a
    refund is final, a charge wins over a release, and a repeated change does nothing. Every method returns the change
    of the counters, or None when there is nothing to change.
    """

    operation_id: UUID
    workspace_id: UUID
    period_id: UUID
    amount: int
    expires_at: datetime
    status: ReservationStatus = ReservationStatus.RESERVED
    pack_id: UUID | None = None
    id: UUID = field(default_factory=uuid4)

    def settle(self, started_at: datetime) -> UsageChange | None:
        """Charge the interview. A start after ``expires_at`` never counts, whether it comes before a release or not."""
        if self.status in (ReservationStatus.SETTLED, ReservationStatus.REFUNDED) or started_at > self.expires_at:
            return None
        held = self._held()
        self.status = ReservationStatus.SETTLED
        return UsageChange(used=self.amount, reserved=-held)

    def release(self) -> UsageChange | None:
        """Give the interview back because it did not start."""
        if self.status != ReservationStatus.RESERVED:
            return None
        self.status = ReservationStatus.RELEASED
        return UsageChange(reserved=-self.amount)

    def refund(self) -> UsageChange | None:
        """Give the interview back because the service failed. It can be known before the start of the interview is."""
        if self.status == ReservationStatus.REFUNDED:
            return None
        charged = self.amount if self.status == ReservationStatus.SETTLED else 0
        held = self._held()
        self.status = ReservationStatus.REFUNDED
        return UsageChange(used=-charged, reserved=-held)

    def _held(self) -> int:
        return self.amount if self.status == ReservationStatus.RESERVED else 0
