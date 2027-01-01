from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from uuid import UUID

from platform_core.billing.domain.errors import (
    PlanNotAvailableError,
    PlanRequiredError,
    PlanTermsError,
    SeatLimitReachedError,
    SeatsTakenError,
)
from platform_core.billing.domain.payments import PaidSubscription
from platform_core.billing.domain.plans import UNLIMITED, InterviewLimit, Plan, PlanLimits
from platform_core.billing.domain.usage_period import UsagePeriod, find_month_around

# The usage without limits is counted by calendar months, so it starts at the beginning of a month.
UNLIMITED_SINCE = datetime(2026, 1, 1, tzinfo=UTC)


class SubscriptionStatus(StrEnum):
    ACTIVE = "active"
    INACTIVE = "inactive"


@dataclass(frozen=True)
class PlanTerms:
    """What the platform team agreed on. The plans with fixed values leave them empty."""

    seats: int | None = None
    period_end: datetime | None = None


@dataclass
class Subscription:
    """The only subscription of a workspace. A new plan replaces the old one, and the audit keeps the history.

    ``period_start`` is the activation and ``period_end`` is the moment when the plan stops, not the end of a month.
    Without ``period_end`` the plan has no end. The plan is empty in an organization that never had one.
    ``paid_subscription_id`` names the online subscription that gave the plan.
    """

    workspace_id: UUID
    plan: Plan | None = None
    period_start: datetime | None = None
    period_end: datetime | None = None
    seats: int | None = None
    interviews_per_seat: int | None = None
    paid_subscription_id: str | None = None

    @classmethod
    def trial(cls, workspace_id: UUID, start: datetime) -> "Subscription":
        return cls(workspace_id, Plan.TRIAL, period_start=start, seats=1)

    def without_limits(self) -> "Subscription":
        """Return what is in force instead of the stored plan. It has no end, and only ``unlimited`` limits fit it.

        A personal workspace always has a plan, so an empty one belongs to an organization.
        """
        is_personal = self.plan is not None and not self.plan.is_for_organizations
        return Subscription(
            self.workspace_id,
            Plan.PRO if is_personal else Plan.TEAM,
            period_start=UNLIMITED_SINCE,
            seats=UNLIMITED,
            interviews_per_seat=1,
        )

    @property
    def status(self) -> SubscriptionStatus:
        """What is stored. A finished period does not change it, so ask ``is_in_force`` about the rights."""
        return SubscriptionStatus.INACTIVE if self.plan is None else SubscriptionStatus.ACTIVE

    def is_in_force(self, now: datetime) -> bool:
        return self.plan is not None and (self.period_end is None or now < self.period_end)

    def assign(self, plan: Plan, terms: PlanTerms, limits: PlanLimits, *, seats_taken: int, now: datetime) -> None:
        """A change of the current plan keeps its activation date, because the monthly periods count from it."""
        start = self.period_start if self.plan == plan and self.is_in_force(now) else None
        start = start or now
        seats, end = _resolve_terms(plan, terms, limits, start)
        if end <= now:
            raise PlanTermsError("period_end must be in the future")
        if seats < seats_taken:
            raise SeatsTakenError()
        self.plan, self.seats, self.period_start, self.period_end = plan, seats, start, end
        self.interviews_per_seat = limits.team_interviews_per_seat if plan == Plan.TEAM else None
        self.paid_subscription_id = None

    def is_given_by_hand(self, now: datetime) -> bool:
        """Tell whether the platform team gave a full plan that is in force. A payment does not replace it."""
        return self.plan in (Plan.PRO, Plan.TEAM) and self.paid_subscription_id is None and self.is_in_force(now)

    def follow_payment(self, paid: PaidSubscription, limits: PlanLimits, *, is_organization: bool) -> None:
        """Take over what the customer pays for. The seats may be fewer than are taken: then nobody new can join."""
        check_plan_is_available(paid.plan, is_organization=is_organization)
        if paid.plan != Plan.TEAM:
            self.interviews_per_seat = None
        elif self.paid_subscription_id != paid.id or self.interviews_per_seat is None:
            self.interviews_per_seat = limits.team_interviews_per_seat
        self.plan, self.seats, self.paid_subscription_id = paid.plan, paid.seats, paid.id
        self.period_start, self.period_end = paid.started_at, paid.plan_end

    def check_invitation(self, seats_taken: int, now: datetime) -> None:
        """``seats_taken`` already includes the new invitation."""
        if self.seats is None or not self.is_in_force(now):
            raise PlanRequiredError()
        if seats_taken > self.seats:
            raise SeatLimitReachedError()

    def interview_limit(self, limits: PlanLimits, now: datetime) -> InterviewLimit:
        if not self.is_in_force(now):
            return InterviewLimit(0, is_monthly=False)
        match self.plan:
            case Plan.TRIAL:
                return InterviewLimit(limits.trial_interviews, is_monthly=False)
            case Plan.PRO:
                return InterviewLimit(limits.pro_interviews, is_monthly=True)
            case Plan.TEAM_PILOT:
                return InterviewLimit(limits.team_pilot_interviews, is_monthly=False)
            case _:
                return InterviewLimit((self.seats or 0) * (self.interviews_per_seat or 0), is_monthly=True)

    def quiz_limit(self, limits: PlanLimits, now: datetime) -> int:
        """Return the quizzes of one period. Unlike the interviews, a new value of the configuration acts at once."""
        if not self.is_in_force(now):
            return 0
        match self.plan:
            case Plan.TRIAL:
                return limits.trial_quizzes
            case Plan.PRO:
                return limits.pro_quizzes
            case Plan.TEAM_PILOT:
                return limits.team_pilot_quizzes
            case _:
                return (self.seats or 0) * limits.team_quizzes_per_seat

    def current_period(self, limits: PlanLimits, now: datetime) -> UsagePeriod | None:
        """Return the period as it is before its first interview, or None without a plan in force."""
        if self.plan is None or self.period_start is None or not self.is_in_force(now):
            return None
        limit = self.interview_limit(limits, now)
        start, end = find_month_around(self.period_start, now) if limit.is_monthly else (self.period_start, None)
        return UsagePeriod(self.workspace_id, self.plan, start, end, limit.amount)

    def renews_at(self, period: UsagePeriod) -> datetime | None:
        """Return the start of the next period, or None when the plan gives no more interviews before its end."""
        if period.ends_at is None or (self.period_end is not None and self.period_end <= period.ends_at):
            return None
        return period.ends_at


def check_plan_is_available(plan: Plan, *, is_organization: bool) -> None:
    """The trial starts only with a personal workspace, so nobody gets it again."""
    if plan == Plan.TRIAL or plan.is_for_organizations != is_organization:
        raise PlanNotAvailableError()


def _resolve_terms(plan: Plan, terms: PlanTerms, limits: PlanLimits, start: datetime) -> tuple[int, datetime]:
    if plan != Plan.TEAM and terms.seats is not None:
        raise PlanTermsError(f"The number of seats of {plan} is fixed")
    if plan == Plan.TEAM_PILOT:
        if terms.period_end is not None:
            raise PlanTermsError(f"The duration of {plan} is fixed")
        return limits.team_pilot_seats, start + timedelta(days=limits.team_pilot_days)
    if terms.period_end is None:
        raise PlanTermsError(f"period_end is required for {plan}")
    if plan == Plan.TEAM:
        if terms.seats is None:
            raise PlanTermsError(f"seats is required for {plan}")
        return terms.seats, terms.period_end
    return 1, terms.period_end
