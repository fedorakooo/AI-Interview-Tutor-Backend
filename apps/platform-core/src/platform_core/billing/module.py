"""Wires the module by hand."""

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass

from fastapi import APIRouter
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from platform_core.billing.adapters.unit_of_work import BillingUnitOfWork
from platform_core.billing.adapters.workspace_step import BillingWorkspaceStep
from platform_core.billing.api.admin_routes import create_billing_admin_router
from platform_core.billing.api.errors import BILLING_ERRORS
from platform_core.billing.api.legacy_routes import create_legacy_billing_router
from platform_core.billing.api.workspace_routes import create_workspace_billing_router
from platform_core.billing.application.background import CheckUsage, NotifyAboutPlanEnds
from platform_core.billing.application.entitlements import GetEntitlements
from platform_core.billing.application.interfaces import IInterviewUsage, IPlanNotifier, IQuizUsage
from platform_core.billing.application.interview_usage import InterviewUsage
from platform_core.billing.application.payment_interfaces import IPaymentProvider
from platform_core.billing.application.plan_assignment import AssignPlan
from platform_core.billing.application.plan_requests import ClosePlanRequest, ListPlanRequests, RequestPlan
from platform_core.billing.application.quiz_usage import QuizUsage
from platform_core.billing.domain.plans import PlanLimits
from platform_core.billing.payments import build_payments
from platform_core.config import Settings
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
    quiz_usage: IQuizUsage
    background_tasks: Sequence[BackgroundTask]
    payment_provider: IPaymentProvider | None
    close: Callable[[], Awaitable[None]]


def build_billing(
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    notifier: IPlanNotifier,
    clock: Clock = utc_now,
) -> BillingModule:
    def unit_of_work() -> BillingUnitOfWork:
        return BillingUnitOfWork(session_factory)

    limits = PlanLimits(**settings.billing.model_dump())
    payments = build_payments(settings, unit_of_work, limits, clock)
    get_entitlements = GetEntitlements(unit_of_work, limits, clock)

    router = APIRouter(prefix="/api/v1")
    for item in (
        create_workspace_billing_router(get_entitlements, RequestPlan(unit_of_work)),
        create_billing_admin_router(
            AssignPlan(unit_of_work, limits, clock),
            ListPlanRequests(unit_of_work),
            ClosePlanRequest(unit_of_work, limits, clock),
        ),
        create_legacy_billing_router(get_entitlements),
        *payments.routers,
    ):
        router.include_router(item)
    return BillingModule(
        router=router,
        errors=BILLING_ERRORS,
        workspace_step=BillingWorkspaceStep(),
        interview_usage=InterviewUsage(BillingUnitOfWork.sharing, limits, notifier, clock),
        quiz_usage=QuizUsage(BillingUnitOfWork.sharing, limits, clock),
        background_tasks=(
            BackgroundTask(
                "plan end notices", NotifyAboutPlanEnds(unit_of_work, notifier, clock), interval_seconds=600
            ),
            BackgroundTask("usage check", CheckUsage(unit_of_work), interval_seconds=3600),
            *payments.background_tasks,
        ),
        payment_provider=payments.tools.provider,
        close=payments.close,
    )
