from calendar import monthrange
from dataclasses import dataclass, field
from datetime import UTC, datetime
from uuid import UUID, uuid4

from platform_core.billing.domain.plans import Plan

USAGE_THRESHOLDS = (80, 100)


@dataclass(frozen=True)
class UsageChange:
    """What an operation adds to the counters of a period."""

    used: int = 0
    reserved: int = 0


@dataclass
class UsagePeriod:
    """The interviews of a workspace for one month, or for the whole plan when ``ends_at`` is empty.

    ``used + reserved`` can exceed the limit only by an interview that started in time but was reported after its
    reservation had been released and given to another one. The limit never goes down within a period.
    """

    workspace_id: UUID
    plan: Plan
    starts_at: datetime
    ends_at: datetime | None
    interview_limit: int
    used: int = 0
    reserved: int = 0
    notified_percent: int = 0
    id: UUID = field(default_factory=uuid4)

    def take_threshold(self) -> int | None:
        """Return the threshold that the usage has reached for the first time, and remember it.

        When one interview passes both thresholds, only the higher one is returned.
        """
        passed = [item for item in USAGE_THRESHOLDS if self.used * 100 >= self.interview_limit * item]
        if self.interview_limit == 0 or not passed or passed[-1] <= self.notified_percent:
            return None
        self.notified_percent = passed[-1]
        return self.notified_percent


def find_month_around(activation: datetime, now: datetime) -> tuple[datetime, datetime]:
    """Return the month that contains ``now``, counted in UTC from the activation.

    Every boundary is calculated from the activation itself, so after 31 January and the last day of February comes
    31 March.
    """
    activation, now = activation.astimezone(UTC), now.astimezone(UTC)
    months = (now.year - activation.year) * 12 + now.month - activation.month
    if _add_months(activation, months) > now:
        months -= 1
    months = max(months, 0)
    return _add_months(activation, months), _add_months(activation, months + 1)


def _add_months(moment: datetime, months: int) -> datetime:
    years, month = divmod(moment.month - 1 + months, 12)
    year, month = moment.year + years, month + 1
    return moment.replace(year=year, month=month, day=min(moment.day, monthrange(year, month)[1]))
