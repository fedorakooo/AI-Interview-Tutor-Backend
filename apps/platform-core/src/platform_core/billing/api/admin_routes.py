"""Routes of the platform team. Every change is recorded in the audit."""

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import AwareDatetime, BaseModel, Field

from platform_core.billing.api.workspace_routes import PlanRequestResponse
from platform_core.billing.application.plan_assignment import AssignPlan
from platform_core.billing.application.plan_requests import ClosePlanRequest, ListPlanRequests, PlanRequestDetails
from platform_core.billing.domain.plan_request import PlanRequestStatus
from platform_core.billing.domain.plans import Plan
from platform_core.billing.domain.subscription import PlanTerms, Subscription, SubscriptionStatus
from platform_core.identity.public import PlatformAdmin
from platform_core.workspaces.public import WorkspaceKind

RESPONSES: dict[int | str, dict[str, Any]] = {
    403: {"description": "Only for the platform team"},
    404: {"description": "Not found, or the organization is closed"},
    409: {"description": "The plan does not fit the workspace, or it has fewer seats than are taken"},
}


class PlanTermsRequest(BaseModel):
    seats: int | None = Field(default=None, ge=1, le=10_000, description="Required for team, fixed for other plans")
    period_end: AwareDatetime | None = Field(
        default=None, description="The end of the plan. Required for pro and team, fixed for team_pilot"
    )

    def to_terms(self) -> PlanTerms:
        return PlanTerms(self.seats, self.period_end)


class PlanAssignmentRequest(PlanTermsRequest):
    plan: Literal[Plan.PRO, Plan.TEAM_PILOT, Plan.TEAM]


class SubscriptionResponse(BaseModel):
    workspace_id: UUID
    plan: Plan | None
    status: SubscriptionStatus
    period_start: datetime | None
    period_end: datetime | None
    seats: int | None
    interviews_per_seat: int | None

    @classmethod
    def from_subscription(cls, subscription: Subscription) -> "SubscriptionResponse":
        return cls(
            workspace_id=subscription.workspace_id,
            plan=subscription.plan,
            status=subscription.status,
            period_start=subscription.period_start,
            period_end=subscription.period_end,
            seats=subscription.seats,
            interviews_per_seat=subscription.interviews_per_seat,
        )


class PlanRequestDetailsResponse(PlanRequestResponse):
    workspace_kind: WorkspaceKind
    workspace_name: str
    owner_user_id: UUID
    resolved_by: UUID | None
    resolved_at: datetime | None

    @classmethod
    def from_details(cls, details: PlanRequestDetails) -> "PlanRequestDetailsResponse":
        request, workspace = details.request, details.workspace
        return cls(
            **PlanRequestResponse.from_request(request).model_dump(),
            workspace_kind=workspace.kind,
            workspace_name=workspace.name,
            owner_user_id=workspace.owner_user_id,
            resolved_by=request.resolved_by,
            resolved_at=request.resolved_at,
        )


class PlanRequestsResponse(BaseModel):
    plan_requests: list[PlanRequestDetailsResponse]
    total: int


def create_billing_admin_router(
    assign_plan: AssignPlan, list_requests: ListPlanRequests, close_request: ClosePlanRequest
) -> APIRouter:
    router = APIRouter(prefix="/billing/admin", tags=["Billing administration"])

    @router.put("/workspaces/{workspace_id}/subscription", responses=RESPONSES)
    async def assign(workspace_id: UUID, admin: PlatformAdmin, body: PlanAssignmentRequest) -> SubscriptionResponse:
        """Give a plan, or change the seats and the end of the current one, which keeps its activation date."""
        subscription = await assign_plan(workspace_id, body.plan, body.to_terms(), actor_user_id=admin.user_id)
        return SubscriptionResponse.from_subscription(subscription)

    @router.get("/plan-requests", responses={403: RESPONSES[403]})
    async def get_plan_requests(
        _: PlatformAdmin,
        status: PlanRequestStatus | None = None,
        page: Annotated[int, Query(ge=1)] = 1,
        limit: Annotated[int, Query(ge=1, le=100)] = 30,
    ) -> PlanRequestsResponse:
        """Return the requests from the oldest one. Without ``status``, the closed ones are included."""
        found, total = await list_requests(status, page=page, limit=limit)
        return PlanRequestsResponse(
            plan_requests=[PlanRequestDetailsResponse.from_details(item) for item in found], total=total
        )

    @router.post("/plan-requests/{request_id}/close", responses=RESPONSES)
    async def close(request_id: UUID, admin: PlatformAdmin, body: PlanTermsRequest) -> PlanRequestDetailsResponse:
        """Give the requested plan to the workspace and close the request."""
        closed = await close_request(request_id, body.to_terms(), actor_user_id=admin.user_id)
        return PlanRequestDetailsResponse.from_details(closed)

    return router
