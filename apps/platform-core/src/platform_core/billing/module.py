"""Wires the module by hand."""

from dataclasses import dataclass

from fastapi import APIRouter
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from platform_core.billing.adapters.unit_of_work import BillingUnitOfWork
from platform_core.billing.adapters.workspace_step import BillingWorkspaceStep
from platform_core.billing.api.admin_routes import create_billing_admin_router
from platform_core.billing.api.errors import BILLING_ERRORS
from platform_core.billing.api.legacy_routes import create_legacy_billing_router
from platform_core.billing.api.workspace_routes import create_workspace_billing_router
from platform_core.billing.application.entitlements import GetEntitlements
from platform_core.billing.application.plan_assignment import AssignPlan
from platform_core.billing.application.plan_requests import ClosePlanRequest, ListPlanRequests, RequestPlan
from platform_core.billing.domain.plans import PlanLimits
from platform_core.config import BillingSettings
from platform_core.platform.http.errors import ErrorTable
from platform_core.workspaces.public import IWorkspaceStep


@dataclass(frozen=True)
class BillingModule:
    router: APIRouter
    errors: ErrorTable
    workspace_step: IWorkspaceStep


def build_billing(settings: BillingSettings, session_factory: async_sessionmaker[AsyncSession]) -> BillingModule:
    def unit_of_work() -> BillingUnitOfWork:
        return BillingUnitOfWork(session_factory)

    limits = PlanLimits(**settings.model_dump())
    get_entitlements = GetEntitlements(unit_of_work, limits)

    router = APIRouter(prefix="/api/v1")
    for item in (
        create_workspace_billing_router(get_entitlements, RequestPlan(unit_of_work)),
        create_billing_admin_router(
            AssignPlan(unit_of_work, limits), ListPlanRequests(unit_of_work), ClosePlanRequest(unit_of_work, limits)
        ),
        create_legacy_billing_router(get_entitlements),
    ):
        router.include_router(item)
    return BillingModule(router, BILLING_ERRORS, BillingWorkspaceStep())
