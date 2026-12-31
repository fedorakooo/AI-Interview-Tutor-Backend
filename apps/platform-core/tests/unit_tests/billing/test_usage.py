from datetime import UTC, datetime, timedelta, timezone
from itertools import permutations
from uuid import uuid4

import pytest

from platform_core.billing.domain.credits import ModelPrice, ModelUsage
from platform_core.billing.domain.plans import Plan, PlanLimits
from platform_core.billing.domain.reservation import Reservation, ReservationStatus
from platform_core.billing.domain.subscription import PlanTerms, Subscription
from platform_core.billing.domain.usage_period import UsageChange, UsagePeriod, find_month_around
from platform_core.config import BillingSettings

JANUARY = datetime(2027, 1, 31, 12, 30, tzinfo=UTC)
YEAR = JANUARY + timedelta(days=365)
LIMITS = PlanLimits(**BillingSettings().model_dump())
DEADLINE = JANUARY + timedelta(minutes=30)


def day(month: int, number: int, year: int = 2027) -> datetime:
    return JANUARY.replace(year=year, month=month, day=number)


def subscription(plan: Plan, seats: int | None = None, end: datetime | None = None) -> Subscription:
    found = Subscription(uuid4())
    found.assign(plan, PlanTerms(seats, end), LIMITS, seats_taken=1, now=JANUARY)
    return found


def test_months_count_from_the_activation_and_use_the_last_day_of_a_short_month() -> None:
    boundaries = [JANUARY, day(2, 28), day(3, 31), day(4, 30), day(5, 31)]
    for start, end in zip(boundaries, boundaries[1:], strict=False):
        assert find_month_around(JANUARY, start) == (start, end)
        assert find_month_around(JANUARY, end - timedelta(microseconds=1)) == (start, end)


@pytest.mark.parametrize(
    ("activation", "now", "expected"),
    [
        # A leap year, the end of a year, and a clock that is a little behind the activation.
        (day(1, 31, 2028), day(2, 29, 2028), (day(2, 29, 2028), day(3, 31, 2028))),
        (day(12, 31), day(1, 15, 2028), (day(12, 31), day(1, 31, 2028))),
        (JANUARY, JANUARY - timedelta(seconds=1), (JANUARY, day(2, 28))),
    ],
)
def test_months_at_unusual_dates(activation: datetime, now: datetime, expected: tuple[datetime, datetime]) -> None:
    assert find_month_around(activation, now) == expected


def test_months_do_not_depend_on_the_time_zone_of_the_values() -> None:
    east = timezone(timedelta(hours=14))
    assert find_month_around(JANUARY.astimezone(east), day(3, 1).astimezone(east)) == (day(2, 28), day(3, 31))


@pytest.mark.parametrize(
    ("found", "limit", "is_monthly"),
    [
        (Subscription.trial(uuid4(), JANUARY), 3, False),
        (subscription(Plan.PRO, end=YEAR), 30, True),
        (subscription(Plan.TEAM_PILOT), 10, False),
        (subscription(Plan.TEAM, 5, YEAR), 100, True),
    ],
)
def test_first_period_of_every_plan(found: Subscription, limit: int, is_monthly: bool) -> None:
    period = found.current_period(LIMITS, JANUARY)
    assert period is not None
    assert (period.plan, period.starts_at, period.interview_limit) == (found.plan, JANUARY, limit)
    assert period.ends_at == (day(2, 28) if is_monthly else None)
    assert found.renews_at(period) == period.ends_at


def test_one_time_plans_do_not_renew() -> None:
    trial, pilot = Subscription.trial(uuid4(), JANUARY), subscription(Plan.TEAM_PILOT)
    later = trial.current_period(LIMITS, day(12, 1))
    assert later is not None and (later.starts_at, later.ends_at) == (JANUARY, None)
    last_moment = JANUARY + timedelta(days=30) - timedelta(microseconds=1)
    period = pilot.current_period(LIMITS, last_moment)
    assert period is not None and (period.starts_at, pilot.renews_at(period)) == (JANUARY, None)
    assert pilot.current_period(LIMITS, JANUARY + timedelta(days=30)) is None


def test_there_is_no_period_without_a_plan_in_force() -> None:
    assert Subscription(uuid4()).current_period(LIMITS, JANUARY) is None
    assert subscription(Plan.PRO, end=YEAR).current_period(LIMITS, YEAR) is None


@pytest.mark.parametrize(("end", "is_renewed"), [(day(2, 28), False), (day(2, 28) + timedelta(hours=1), True)])
def test_last_period_is_not_renewed(end: datetime, is_renewed: bool) -> None:
    found = subscription(Plan.PRO, end=end)
    period = found.current_period(LIMITS, JANUARY)
    assert period is not None
    assert found.renews_at(period) == (day(2, 28) if is_renewed else None)


def test_every_threshold_is_taken_once() -> None:
    period = UsagePeriod(uuid4(), Plan.TEAM, JANUARY, day(2, 28), interview_limit=10)
    taken = []
    # A refund goes back below a threshold, and a new seat raises the limit.
    for used, limit in ((7, 10), (8, 10), (7, 10), (8, 10), (9, 10), (10, 10), (9, 10), (10, 10), (25, 30), (30, 30)):
        period.used, period.interview_limit = used, limit
        taken.append(period.take_threshold())
    assert taken == [None, 80, None, None, None, 100, None, None, None, None]


def test_one_interview_over_both_thresholds_takes_the_higher_one() -> None:
    period = UsagePeriod(uuid4(), Plan.TEAM, JANUARY, day(2, 28), interview_limit=1, used=1)
    assert (period.take_threshold(), period.take_threshold()) == (100, None)
    empty = UsagePeriod(uuid4(), Plan.TEAM, JANUARY, day(2, 28), interview_limit=0)
    assert empty.take_threshold() is None


def reservation() -> Reservation:
    return Reservation(uuid4(), uuid4(), uuid4(), amount=1, expires_at=DEADLINE)


def apply(item: Reservation, message: str) -> UsageChange:
    if message == "start":
        return item.settle(JANUARY) or UsageChange()
    if message == "late start":
        return item.settle(DEADLINE + timedelta(microseconds=1)) or UsageChange()
    return (item.release() if message == "release" else item.refund()) or UsageChange()


@pytest.mark.parametrize(
    ("messages", "status", "used"),
    [
        (("start",), ReservationStatus.SETTLED, 1),
        (("release",), ReservationStatus.RELEASED, 0),
        (("refund",), ReservationStatus.REFUNDED, 0),
        (("start", "release"), ReservationStatus.SETTLED, 1),
        (("start", "refund"), ReservationStatus.REFUNDED, 0),
        (("release", "refund"), ReservationStatus.REFUNDED, 0),
        (("start", "release", "refund"), ReservationStatus.REFUNDED, 0),
        (("late start", "release"), ReservationStatus.RELEASED, 0),
    ],
)
def test_every_order_and_repeat_gives_the_same_result(
    messages: tuple[str, ...], status: ReservationStatus, used: int
) -> None:
    for order in permutations(messages * 2):
        item, reserved, charged = reservation(), 1, 0
        for message in order:
            change = apply(item, message)
            reserved, charged = reserved + change.reserved, charged + change.used
            assert reserved >= 0 and charged in (0, 1), order
        assert (item.status, reserved, charged) == (status, 0, used), order


def test_start_at_the_deadline_is_in_time() -> None:
    assert reservation().settle(DEADLINE) == UsageChange(used=1, reserved=-1)


@pytest.mark.parametrize(
    ("input_tokens", "output_tokens", "price", "cost"),
    [
        (1_000_000, 0, ModelPrice(150_000, 600_000), 150_000),
        (1000, 500, ModelPrice(150_000, 600_000), 450),
        # 0.5 and 0.45 of a microdollar.
        (1, 0, ModelPrice(500_000, 0), 1),
        (3, 0, ModelPrice(150_000, 0), 0),
        (0, 0, ModelPrice(1, 1), 0),
        (10, 10, None, None),
        (None, 10, ModelPrice(1, 1), None),
        (10, None, ModelPrice(1, 1), None),
    ],
)
def test_cost_is_a_whole_number_of_microdollars(
    input_tokens: int | None, output_tokens: int | None, price: ModelPrice | None, cost: int | None
) -> None:
    usage = ModelUsage(uuid4(), uuid4(), "provider", "model", input_tokens, output_tokens, JANUARY)
    assert usage.cost(price) == cost
