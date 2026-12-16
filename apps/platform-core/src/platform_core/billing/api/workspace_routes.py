from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Response
from pydantic import BaseModel, Field

from platform_core.billing.application.entitlements import Entitlements, GetEntitlements
from platform_core.billing.application.plan_requests import RequestPlan
from platform_core.billing.domain.plan_request import PlanRequest, PlanRequestStatus
from platform_core.billing.domain.plans import Plan
from platform_core.billing.domain.subscription import SubscriptionStatus
from platform_core.identity.public import CurrentUser
from platform_core.workspaces.public import ACCESS_RESPONSES


class SeatsResponse(BaseModel):
    total: int = Field(description="0 without a plan")
    taken: int = Field(description="Active members, including the owner and the admins, and pending invitations")


class InterviewLimitResponse(BaseModel):
    limit: int = Field(description="0 when no plan is in force. The limit is not enforced until step 5.1")
    is_monthly: bool = Field(description="False when the interviews are given once for the whole plan")


class UsageResponse(BaseModel):
    interviews_used: int = 0
    interviews_reserved: int = 0


class EntitlementsResponse(BaseModel):
    plan: Plan | None = Field(description="Empty in an organization that never had a plan")
    status: SubscriptionStatus = Field(description="Inactive without a plan and after its end")
    period_start: datetime | None = Field(description="The activation of the plan")
    period_end: datetime | None = Field(description="The end of the plan. Empty when it has no end")
    seats: SeatsResponse
    interviews: InterviewLimitResponse
    usage: UsageResponse = Field(
        default_factory=UsageResponse,
        description="Not filled yet: always zeros until step 5.1 of the migration plan adds the accounting of usage",
    )

    @classmethod
    def from_entitlements(cls, found: Entitlements) -> "EntitlementsResponse":
        subscription = found.subscription
        return cls(
            plan=subscription.plan,
            status=SubscriptionStatus.ACTIVE if found.is_in_force else SubscriptionStatus.INACTIVE,
            period_start=subscription.period_start,
            period_end=subscription.period_end,
            seats=SeatsResponse(total=subscription.seats or 0, taken=found.seats_taken),
            interviews=InterviewLimitResponse(limit=found.interviews.amount, is_monthly=found.interviews.is_monthly),
        )


class PlanRequestCreateRequest(BaseModel):
    plan: Literal[Plan.PRO, Plan.TEAM_PILOT, Plan.TEAM]


class PlanRequestResponse(BaseModel):
    id: UUID
    workspace_id: UUID
    requested_plan: Plan
    status: PlanRequestStatus
    created_at: datetime

    @classmethod
    def from_request(cls, request: PlanRequest) -> "PlanRequestResponse":
        return cls(
            id=request.id,
            workspace_id=request.workspace_id,
            requested_plan=request.requested_plan,
            status=request.status,
            created_at=request.created_at,
        )


def create_workspace_billing_router(get_entitlements: GetEntitlements, request_plan: RequestPlan) -> APIRouter:
    router = APIRouter(prefix="/workspaces/{workspace_id}", tags=["Billing"])

    @router.get("/billing/entitlements", responses=ACCESS_RESPONSES)
    async def get_workspace_entitlements(workspace_id: UUID, user: CurrentUser) -> EntitlementsResponse:
        """Show the plan to the owner of the workspace and to the admins of an organization."""
        return EntitlementsResponse.from_entitlements(await get_entitlements(workspace_id, user.user_id))

    @router.post(
        "/plan-requests",
        status_code=201,
        responses={
            **ACCESS_RESPONSES,
            200: {"model": PlanRequestResponse, "description": "The same plan was requested before and is still open"},
            409: {"description": "The plan is for another kind of workspace"},
        },
    )
    async def create_plan_request(
        workspace_id: UUID, user: CurrentUser, body: PlanRequestCreateRequest, response: Response
    ) -> PlanRequestResponse:
        """Ask the platform team for a plan. Only the owner can do it."""
        requested = await request_plan(workspace_id, user.user_id, body.plan)
        if not requested.is_new:
            response.status_code = 200
        return PlanRequestResponse.from_request(requested.request)

    return router
