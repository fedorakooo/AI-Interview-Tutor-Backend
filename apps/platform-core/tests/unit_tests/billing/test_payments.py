from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from pydantic import SecretStr, ValidationError

from platform_core.billing.domain.errors import PlanNotAvailableError
from platform_core.billing.domain.payments import (
    GRACE_PERIOD,
    PaidSubscription,
    PaymentStatus,
    ProviderSubscription,
    choose_subscription,
)
from platform_core.billing.domain.plans import Plan, PlanLimits
from platform_core.billing.domain.subscription import PlanTerms, Subscription
from platform_core.config import BillingSettings, PaymentSettings

START = datetime(2026, 1, 31, 12, tzinfo=UTC)
FEBRUARY = START.replace(month=2, day=28)
LIMITS = PlanLimits(**BillingSettings().model_dump())
WORKSPACE = uuid4()
REMOTE = ProviderSubscription("sub_1", "cus_1", WORKSPACE, Plan.TEAM, 5, PaymentStatus.ACTIVE, START, FEBRUARY)


def copy(
    remote: ProviderSubscription, now: datetime = START, known: PaidSubscription | None = None
) -> PaidSubscription:
    assert remote.plan is not None
    return PaidSubscription.copy(remote, WORKSPACE, remote.plan, known, now)


def test_an_active_plan_waits_for_the_news_about_its_renewal() -> None:
    assert copy(REMOTE).plan_end == FEBRUARY + GRACE_PERIOD
    assert GRACE_PERIOD == timedelta(days=7)


def test_a_cancelled_plan_ends_with_the_paid_month() -> None:
    assert copy(replace(REMOTE, cancels_at=FEBRUARY)).plan_end == FEBRUARY


def test_the_grace_period_counts_from_the_first_failure() -> None:
    failed_at = FEBRUARY + timedelta(hours=1)
    overdue = replace(REMOTE, status=PaymentStatus.PAST_DUE, paid_period_end=START.replace(month=3))
    first = copy(overdue, failed_at)
    assert first.plan_end == failed_at + GRACE_PERIOD
    again = copy(overdue, failed_at + timedelta(days=3), first)
    assert again.plan_end == first.plan_end
    # The provider can give up before the grace period ends.
    given_up = replace(overdue, status=PaymentStatus.ENDED, ended_at=failed_at + timedelta(days=5), ended_unpaid=True)
    assert copy(given_up, failed_at + timedelta(days=5), again).plan_end == first.plan_end
    paid = copy(replace(overdue, status=PaymentStatus.ACTIVE), failed_at + timedelta(days=6), again)
    assert (paid.overdue_since, paid.plan_end) == (None, START.replace(month=3) + GRACE_PERIOD)


def test_an_ended_plan_stops_at_once() -> None:
    ended_at = START + timedelta(days=3)
    assert copy(replace(REMOTE, status=PaymentStatus.ENDED, ended_at=ended_at)).plan_end == ended_at
    # The database requires an end after the start.
    assert copy(replace(REMOTE, status=PaymentStatus.ENDED, ended_at=START)).plan_end > START


def test_a_live_subscription_gives_the_plan() -> None:
    ended = copy(replace(REMOTE, id="ended", status=PaymentStatus.ENDED, ended_at=START))
    pending = copy(replace(REMOTE, id="pending", status=PaymentStatus.PENDING))
    first, second = copy(REMOTE), copy(replace(REMOTE, id="sub_2", started_at=START + timedelta(days=1)))
    expired = copy(replace(REMOTE, id="expired", status=PaymentStatus.EXPIRED))
    before, after = START - timedelta(days=1), START + timedelta(days=1)
    assert choose_subscription([second, first, ended], "ended", START) == first
    assert choose_subscription([second, first], "sub_2", START) == second
    assert choose_subscription([ended], "ended", START) == ended
    # The end is the first news about it, and the plan before it was a trial or nothing.
    assert choose_subscription([ended, pending], None, before) == ended
    assert choose_subscription([ended], None, None) == ended
    # The platform team has given another plan since then.
    assert choose_subscription([ended], None, after) is None
    assert choose_subscription([pending, expired], None, None) is None


def test_the_plan_follows_the_payment() -> None:
    subscription = Subscription.trial(WORKSPACE, START - timedelta(days=5))
    subscription.follow_payment(copy(REMOTE), LIMITS, is_organization=True)
    assert (subscription.plan, subscription.seats, subscription.interviews_per_seat) == (Plan.TEAM, 5, 20)
    assert (subscription.period_start, subscription.paid_subscription_id) == (START, "sub_1")
    current = subscription.current_period(LIMITS, START + timedelta(days=1))
    assert current is not None and (current.interview_limit, subscription.renews_at(current)) == (100, FEBRUARY)
    # A new number for new customers does not change what this one bought.
    subscription.follow_payment(
        copy(replace(REMOTE, seats=6)), replace(LIMITS, team_interviews_per_seat=1), is_organization=True
    )
    assert (subscription.seats, subscription.interviews_per_seat) == (6, 20)

    subscription.assign(Plan.TEAM, PlanTerms(5, FEBRUARY), LIMITS, seats_taken=1, now=START)
    assert subscription.paid_subscription_id is None


@pytest.mark.parametrize("cancels_at", [None, FEBRUARY])
def test_a_cancelled_plan_shows_no_renewal(cancels_at: datetime | None) -> None:
    subscription = Subscription(WORKSPACE)
    subscription.follow_payment(
        copy(replace(REMOTE, plan=Plan.PRO, cancels_at=cancels_at)), LIMITS, is_organization=False
    )
    current = subscription.current_period(LIMITS, START)
    assert current is not None
    assert subscription.renews_at(current) == (None if cancels_at else FEBRUARY)


def test_a_paid_plan_must_fit_the_workspace() -> None:
    subscription = Subscription.trial(WORKSPACE, START)
    with pytest.raises(PlanNotAvailableError):
        subscription.follow_payment(copy(REMOTE), LIMITS, is_organization=False)
    assert subscription == Subscription.trial(WORKSPACE, START)


def test_an_incomplete_configuration_does_not_print_the_keys() -> None:
    with pytest.raises(ValidationError) as error:
        PaymentSettings(provider="stripe", stripe_secret_key=SecretStr("sk_test_hidden"))
    assert "PAYMENTS_STRIPE_WEBHOOK_SECRET" in str(error.value)
    assert "hidden" not in str(error.value) and "input_value" not in str(error.value)


def test_the_environment_does_not_print_the_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PAYMENTS_PROVIDER", "stripe")
    monkeypatch.setenv("PAYMENTS_STRIPE_SECRET_KEY", "sk_test_hidden")
    with pytest.raises(ValidationError) as error:
        PaymentSettings()
    assert "hidden" not in str(error.value)
