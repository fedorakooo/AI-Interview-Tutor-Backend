"""Wires the module by hand."""

from collections.abc import Awaitable, Callable, Sequence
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
from platform_core.billing.application.interfaces import IInterviewUsage, IPlanNotifier, IQuizUsage
from platform_core.billing.application.interview_usage import InterviewUsage
from platform_core.billing.application.payment_interfaces import IPaymentProvider
from platform_core.billing.application.plan_assignment import AssignPlan
from platform_core.billing.application.plan_requests import ClosePlanRequest, ListPlanRequests, RequestPlan
from platform_core.billing.application.quiz_usage import QuizUsage
from platform_core.billing.domain.plans import PlanLimits
from platform_core.billing.payments import Payments, build_payments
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
    """With one organization the usage is counted without limits, so nothing about plans and payments is wired."""

    def unit_of_work() -> BillingUnitOfWork:
        return BillingUnitOfWork(session_factory)

    limits = PlanLimits(**settings.billing.model_dump())
    payments: Payments | None = None
    if settings.single_organization:
        if settings.payments.provider is not None:
            raise ValueError("SINGLE_ORGANIZATION=true has no plans to pay for. Remove PAYMENTS_PROVIDER")
        limits = PlanLimits.unlimited()
    else:
        payments = build_payments(settings, session_factory, limits, clock)

    routers = [create_workspace_billing_router(GetEntitlements(unit_of_work, limits, clock))]
    background_tasks = [BackgroundTask("usage check", CheckUsage(unit_of_work), interval_seconds=3600)]
    if payments is not None:
        routers += [
            create_plan_requests_router(RequestPlan(unit_of_work)),
            create_billing_admin_router(
                AssignPlan(payments.tools), ListPlanRequests(unit_of_work), ClosePlanRequest(payments.tools)
            ),
            *payments.routers,
        ]
        background_tasks += [
            BackgroundTask(
                "plan end notices", NotifyAboutPlanEnds(unit_of_work, notifier, clock), interval_seconds=600
            ),
            *payments.background_tasks,
        ]

    router = APIRouter(prefix="/api/v1")
    for item in routers:
        router.include_router(item)
    return BillingModule(
        router=router,
        errors=BILLING_ERRORS,
        workspace_step=BillingWorkspaceStep(limits),
        interview_usage=InterviewUsage(BillingUnitOfWork.sharing, limits, notifier, clock),
        quiz_usage=QuizUsage(BillingUnitOfWork.sharing, limits, clock),
        background_tasks=background_tasks,
        payment_provider=payments.tools.provider if payments else None,
        close=payments.close if payments else _close_nothing,
    )


async def _close_nothing() -> None:
    """Without payments there is no client to close."""
