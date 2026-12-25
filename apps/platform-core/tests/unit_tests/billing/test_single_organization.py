"""An installation of one organization has nothing about plans and payments."""

from uuid import uuid4

import pytest
from fastapi import FastAPI

from platform_core.billing.domain.plans import UNLIMITED, PlanLimits
from platform_core.billing.domain.subscription import Subscription
from platform_core.config import PaymentSettings, Settings
from platform_core.container import build_container
from platform_core.main import create_app
from platform_core.platform.clock import utc_now

PLAN_TASKS = {"plan end notices", "payments of closed workspaces", "payment check"}


def installation(payments: PaymentSettings | None = None, *, is_single: bool = True) -> Settings:
    return Settings(single_organization=is_single, payments=payments or PaymentSettings(), debug=True)


def billing_paths(app: FastAPI) -> set[str]:
    return {path for path in app.openapi()["paths"] if "billing" in path or "plan-requests" in path}


def task_names(settings: Settings) -> set[str]:
    return {item._name for item in build_container(settings).billing.background_tasks}


def test_only_the_entitlements_are_served() -> None:
    assert billing_paths(create_app(installation())) == {"/api/v1/workspaces/{workspace_id}/billing/entitlements"}
    hosted = billing_paths(create_app(installation(is_single=False)))
    assert {"/api/v1/workspaces/{workspace_id}/plan-requests"} < hosted
    assert any("webhook" in path for path in hosted)


def test_no_task_is_about_plans_and_payments() -> None:
    names = task_names(installation())
    assert names == {"usage check"}
    hosted = task_names(installation(is_single=False))
    assert hosted == names | PLAN_TASKS


def test_payment_provider_stops_the_start() -> None:
    payments = PaymentSettings(provider="local")
    with pytest.raises(ValueError, match="SINGLE_ORGANIZATION=true has no plans to pay for. Remove PAYMENTS_PROVIDER"):
        create_app(installation(payments))
    create_app(installation(payments, is_single=False))


@pytest.mark.parametrize("stored", [Subscription(uuid4()), Subscription.trial(uuid4(), utc_now())])
def test_every_limit_is_the_largest_number(stored: Subscription) -> None:
    limits, now = PlanLimits.unlimited(), utc_now()
    found = stored.without_limits()
    assert found.quiz_limit(limits, now) == found.interview_limit(limits, now).amount == UNLIMITED
    found.check_invitation(1000, now)
