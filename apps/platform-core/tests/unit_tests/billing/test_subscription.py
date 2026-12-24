from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from platform_core.billing.domain.errors import (
    PlanNotAvailableError,
    PlanRequiredError,
    PlanTermsError,
    SeatLimitReachedError,
    SeatsTakenError,
)
from platform_core.billing.domain.plans import UNLIMITED, InterviewLimit, Plan, PlanLimits
from platform_core.billing.domain.subscription import (
    PlanTerms,
    Subscription,
    SubscriptionStatus,
    check_plan_is_available,
)
from platform_core.config import BillingSettings

NOW = datetime(2026, 1, 31, 12, tzinfo=UTC)
LATER = NOW + timedelta(days=10)
YEAR = NOW + timedelta(days=365)
LIMITS = PlanLimits(**BillingSettings().model_dump())


def assigned(plan: Plan, seats: int | None = None, end: datetime | None = None, taken: int = 1) -> Subscription:
    subscription = Subscription(uuid4())
    subscription.assign(plan, PlanTerms(seats, end), LIMITS, seats_taken=taken, now=NOW)
    return subscription


@pytest.mark.parametrize(
    ("subscription", "seats", "end", "interviews"),
    [
        (Subscription.trial(uuid4(), NOW), 1, None, InterviewLimit(3, is_monthly=False)),
        (assigned(Plan.PRO, end=YEAR), 1, YEAR, InterviewLimit(30, is_monthly=True)),
        (assigned(Plan.TEAM_PILOT), 5, NOW + timedelta(days=30), InterviewLimit(10, is_monthly=False)),
        (assigned(Plan.TEAM, 7, YEAR), 7, YEAR, InterviewLimit(140, is_monthly=True)),
    ],
)
def test_plans_have_the_numbers_of_the_specification(
    subscription: Subscription, seats: int, end: datetime | None, interviews: InterviewLimit
) -> None:
    assert (subscription.seats, subscription.period_start, subscription.period_end) == (seats, NOW, end)
    assert subscription.interview_limit(LIMITS, NOW) == interviews
    assert subscription.status == SubscriptionStatus.ACTIVE


@pytest.mark.parametrize(
    ("subscription", "quizzes"),
    [
        (Subscription.trial(uuid4(), NOW), 1),
        (assigned(Plan.PRO, end=YEAR), 10),
        (assigned(Plan.TEAM_PILOT), 5),
        (assigned(Plan.TEAM, 7, YEAR), 35),
        (Subscription(uuid4()), 0),
    ],
)
def test_every_plan_has_its_own_quizzes(subscription: Subscription, quizzes: int) -> None:
    assert subscription.quiz_limit(LIMITS, NOW) == quizzes
    assert subscription.quiz_limit(LIMITS, YEAR + timedelta(days=1)) == (1 if subscription.plan == Plan.TRIAL else 0)


def test_plan_ends_exactly_at_the_end_of_its_period() -> None:
    subscription = assigned(Plan.TEAM, 2, YEAR)
    assert subscription.is_in_force(YEAR - timedelta(microseconds=1))
    assert not subscription.is_in_force(YEAR)
    assert subscription.interview_limit(LIMITS, YEAR).amount == 0


def test_change_of_the_current_plan_keeps_its_activation() -> None:
    subscription = assigned(Plan.TEAM, 5, YEAR)
    subscription.assign(Plan.TEAM, PlanTerms(8, YEAR), LIMITS, seats_taken=5, now=LATER)
    assert (subscription.period_start, subscription.seats) == (NOW, 8)
    # A renewal after the end is a new activation.
    subscription.assign(Plan.TEAM, PlanTerms(8, YEAR + timedelta(days=99)), LIMITS, seats_taken=5, now=YEAR)
    assert subscription.period_start == YEAR


def test_another_plan_starts_at_its_assignment() -> None:
    subscription = assigned(Plan.TEAM_PILOT)
    subscription.assign(Plan.TEAM, PlanTerms(8, YEAR), LIMITS, seats_taken=5, now=LATER)
    assert (subscription.period_start, subscription.interviews_per_seat) == (LATER, 20)


def test_seats_cannot_be_fewer_than_taken() -> None:
    assert assigned(Plan.TEAM, 4, YEAR, taken=4).seats == 4
    with pytest.raises(SeatsTakenError):
        assigned(Plan.TEAM, 3, YEAR, taken=4)
    with pytest.raises(SeatsTakenError):
        assigned(Plan.TEAM_PILOT, taken=6)


@pytest.mark.parametrize(
    ("plan", "seats", "end"),
    [
        (Plan.PRO, None, None),
        (Plan.PRO, 2, YEAR),
        (Plan.PRO, None, NOW),
        (Plan.TEAM, None, YEAR),
        (Plan.TEAM, 3, None),
        (Plan.TEAM_PILOT, 5, None),
        (Plan.TEAM_PILOT, None, YEAR),
    ],
)
def test_wrong_terms_are_refused(plan: Plan, seats: int | None, end: datetime | None) -> None:
    with pytest.raises(PlanTermsError):
        assigned(plan, seats, end)


def test_plan_fits_the_kind_of_the_workspace() -> None:
    available = {
        is_organization: [plan for plan in Plan if _is_available(plan, is_organization)]
        for is_organization in (False, True)
    }
    assert available == {False: [Plan.PRO], True: [Plan.TEAM_PILOT, Plan.TEAM]}


def _is_available(plan: Plan, is_organization: bool) -> bool:
    try:
        check_plan_is_available(plan, is_organization=is_organization)
    except PlanNotAvailableError:
        return False
    return True


def test_seats_are_checked_for_invitations() -> None:
    team = assigned(Plan.TEAM, 2, YEAR)
    team.check_invitation(2, NOW)
    with pytest.raises(SeatLimitReachedError):
        team.check_invitation(3, NOW)
    with pytest.raises(PlanRequiredError):
        team.check_invitation(1, YEAR)
    with pytest.raises(PlanRequiredError):
        Subscription(uuid4()).check_invitation(1, NOW)


@pytest.mark.parametrize(
    ("stored", "plan"),
    [
        (Subscription.trial(uuid4(), NOW), Plan.PRO),
        (assigned(Plan.PRO, end=YEAR), Plan.PRO),
        (Subscription(uuid4()), Plan.TEAM),
        (assigned(Plan.TEAM, 2, YEAR), Plan.TEAM),
    ],
)
def test_installation_without_limits_ignores_the_stored_plan(stored: Subscription, plan: Plan) -> None:
    limits, after_the_plan = PlanLimits.unlimited(), YEAR + timedelta(days=40)
    period = stored.without_limits().current_period(limits, after_the_plan)
    assert period is not None
    assert (period.plan, period.interview_limit) == (plan, UNLIMITED)
    assert (period.starts_at.day, period.starts_at.hour) == (1, 0)
    stored.without_limits().check_invitation(10_000, after_the_plan)
