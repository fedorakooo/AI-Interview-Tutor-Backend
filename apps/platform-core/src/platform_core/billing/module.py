"""Wires the module by hand."""

from collections.abc import Sequence
from dataclasses import dataclass

from fastapi import APIRouter
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from platform_core.billing.adapters.unit_of_work import BillingUnitOfWork
from platform_core.billing.adapters.workspace_step import BillingWorkspaceStep
from platform_core.billing.api.admin_routes import create_billing_admin_router
from platform_core.billing.api.errors import BILLING_ERRORS
from platform_core.billing.api.workspace_routes import create_plan_requests_router, create_workspace_billing_router
from platform_core.billing.application.background import CheckUsage, NotifyAboutPlanEnds
from platform_core.billing.application.entitlements import GetEntitlements
from platform_core.billing.application.interfaces import IInterviewUsage, IPlanNotifier
from platform_core.billing.application.interview_usage import InterviewUsage
from platform_core.billing.application.plan_assignment import AssignPlan
from platform_core.billing.application.plan_requests import ClosePlanRequest, ListPlanRequests, RequestPlan
from platform_core.billing.domain.plans import PlanLimits
from platform_core.config import BillingSettings
from platform_core.platform.background import BackgroundTask
from platform_core.platform.clock import Clock, utc_now
from platform_core.platform.http.errors import ErrorTable
from platform_core.workspaces.public import IWorkspaceStep


@dataclass(frozen=True)
class BillingModule:
    router: APIRouter
    errors: ErrorTable
    workspace_step: IWorkspaceStep
    interview_usage: IInterviewUsage
    background_tasks: Sequence[BackgroundTask]


def build_billing(
    settings: BillingSettings,
    session_factory: async_sessionmaker[AsyncSession],
    notifier: IPlanNotifier,
    clock: Clock = utc_now,
    *,
    is_unlimited: bool = False,
) -> BillingModule:
    """``is_unlimited`` counts the usage without limits. Then there are no plans to request, to give or to end."""

    def unit_of_work() -> BillingUnitOfWork:
        return BillingUnitOfWork(session_factory)

    limits = PlanLimits.unlimited() if is_unlimited else PlanLimits(**settings.model_dump())
    plan_routers = (
        create_plan_requests_router(RequestPlan(unit_of_work)),
        create_billing_admin_router(
            AssignPlan(unit_of_work, limits, clock),
            ListPlanRequests(unit_of_work),
            ClosePlanRequest(unit_of_work, limits, clock),
        ),
    )
    plan_end_notices = BackgroundTask(
        "plan end notices", NotifyAboutPlanEnds(unit_of_work, notifier, clock), interval_seconds=600
    )

    router = APIRouter(prefix="/api/v1")
    for item in (
        create_workspace_billing_router(GetEntitlements(unit_of_work, limits, clock)),
        *(() if is_unlimited else plan_routers),
    ):
        router.include_router(item)
    return BillingModule(
        router=router,
        errors=BILLING_ERRORS,
        workspace_step=BillingWorkspaceStep(limits),
        interview_usage=InterviewUsage(BillingUnitOfWork.sharing, limits, notifier, clock),
        background_tasks=(
            *(() if is_unlimited else (plan_end_notices,)),
            BackgroundTask("usage check", CheckUsage(unit_of_work), interval_seconds=3600),
        ),
    )
