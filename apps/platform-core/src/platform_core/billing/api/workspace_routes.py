from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Response
from pydantic import BaseModel, Field

from platform_core.billing.application.entitlements import Entitlements, GetEntitlements
from platform_core.billing.application.plan_requests import RequestPlan
from platform_core.billing.domain.packs import InterviewPack
from platform_core.billing.domain.payments import PaidSubscription, PaymentStatus
from platform_core.billing.domain.plan_request import PlanRequest, PlanRequestStatus
from platform_core.billing.domain.plans import Plan
from platform_core.billing.domain.subscription import SubscriptionStatus
from platform_core.identity.public import CurrentUser
from platform_core.workspaces.public import ACCESS_RESPONSES


class SeatsResponse(BaseModel):
    total: int = Field(description="0 without a plan")
    taken: int = Field(description="Active members, including the owner and the admins, and pending invitations")


class InterviewLimitResponse(BaseModel):
    limit: int = Field(description="The interviews of the current period, 0 when no plan is in force")
    is_monthly: bool = Field(description="False when the interviews are given once for the whole plan")
    renews_at: datetime | None = Field(
        description="The start of the next period. Empty when the plan gives no more interviews before its end"
    )
    needs_verified_email: bool = Field(description="True while the trial waits for a verified email")


class UsageResponse(BaseModel):
    interviews_used: int = Field(description="Interviews of the current period that were started")
    interviews_reserved: int = Field(description="Interviews that were created and have not started yet")


class QuizAllowanceResponse(BaseModel):
    """The quizzes renew together with the interviews. A quiz takes no interview, and the packs give no quizzes."""

    limit: int = Field(description="The quizzes of the current period, 0 when no plan is in force")
    used: int = Field(description="Without the quizzes that could not be created")


class PackResponse(BaseModel):
    """Interviews that were bought once. They are used after the interviews of the period, the nearest end first."""

    interviews: int = Field(description="Without the refunded ones")
    used: int
    reserved: int
    left: int
    purchased_at: datetime
    expires_at: datetime

    @classmethod
    def from_pack(cls, pack: InterviewPack) -> "PackResponse":
        return cls(
            interviews=pack.interviews - pack.refunded,
            used=pack.used,
            reserved=pack.reserved,
            left=pack.available,
            purchased_at=pack.purchased_at,
            expires_at=pack.expires_at,
        )


class PaymentResponse(BaseModel):
    """The online subscription that gives the plan."""

    status: PaymentStatus
    paid_until: datetime = Field(description="The end of the current month. While the status is past_due, it is unpaid")
    cancels_at: datetime | None = Field(description="Set when the subscription does not renew")
    pending_seats: int | None = Field(description="Added seats wait for their payment: the number after it")
    pending_until: datetime | None = Field(description="The added seats are cancelled if they are not paid until then")
    grace_until: datetime | None = Field(description="After a failed payment, the plan stops at this moment")

    @classmethod
    def from_subscription(cls, paid: PaidSubscription) -> "PaymentResponse":
        return cls(
            status=paid.status,
            paid_until=paid.paid_period_end,
            cancels_at=paid.cancels_at,
            pending_seats=paid.pending_seats,
            pending_until=paid.pending_until,
            grace_until=paid.grace_until,
        )


class EntitlementsResponse(BaseModel):
    plan: Plan | None = Field(description="Empty in an organization that never had a plan")
    status: SubscriptionStatus = Field(description="Inactive without a plan and after its end")
    is_unlimited: bool = Field(
        description="True in an installation without Billing. The usage is counted, but no limit is in force, so the"
        " plan, the limits of the interviews and the quizzes and the total of the seats mean nothing"
    )
    period_start: datetime | None = Field(description="The activation of the plan")
    period_end: datetime | None = Field(
        description="The end of the plan. Empty when it has no end. A plan that is paid online is prolonged with every"
        " payment, and until the renewal is confirmed it works for 7 more days: show ``payment.paid_until`` for it"
    )
    seats: SeatsResponse
    interviews: InterviewLimitResponse
    usage: UsageResponse
    quizzes: QuizAllowanceResponse
    packs: list[PackResponse] = Field(
        description="The packs that have not expired, from the nearest end. They work only while a plan is in force"
    )
    payment: PaymentResponse | None = Field(description="Empty when the plan is not paid online")

    @classmethod
    def from_entitlements(cls, found: Entitlements) -> "EntitlementsResponse":
        subscription, interviews = found.subscription, found.interviews
        return cls(
            plan=subscription.plan,
            status=SubscriptionStatus.ACTIVE if found.is_in_force else SubscriptionStatus.INACTIVE,
            is_unlimited=found.is_unlimited,
            period_start=subscription.period_start,
            period_end=subscription.period_end,
            seats=SeatsResponse(total=subscription.seats or 0, taken=found.seats_taken),
            interviews=InterviewLimitResponse(
                limit=interviews.limit,
                is_monthly=interviews.is_monthly,
                renews_at=interviews.renews_at,
                needs_verified_email=interviews.needs_verified_email,
            ),
            usage=UsageResponse(interviews_used=interviews.used, interviews_reserved=interviews.reserved),
            quizzes=QuizAllowanceResponse(limit=found.quiz_limit, used=found.quizzes_used),
            packs=[PackResponse.from_pack(item) for item in found.packs],
            payment=PaymentResponse.from_subscription(found.paid_subscription) if found.paid_subscription else None,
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


def create_workspace_billing_router(get_entitlements: GetEntitlements) -> APIRouter:
    router = APIRouter(prefix="/workspaces/{workspace_id}", tags=["Billing"])

    @router.get("/billing/entitlements", responses=ACCESS_RESPONSES)
    async def get_workspace_entitlements(workspace_id: UUID, user: CurrentUser) -> EntitlementsResponse:
        """Show the plan to the owner of the workspace and to the admins of an organization."""
        return EntitlementsResponse.from_entitlements(await get_entitlements(workspace_id, user.user_id))

    return router


def create_plan_requests_router(request_plan: RequestPlan) -> APIRouter:
    router = APIRouter(prefix="/workspaces/{workspace_id}", tags=["Billing"])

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
