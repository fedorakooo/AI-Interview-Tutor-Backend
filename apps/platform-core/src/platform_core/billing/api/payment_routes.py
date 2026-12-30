from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field

from platform_core.billing.application.packs import StartPackCheckout
from platform_core.billing.application.payment_checks import ListPaymentIssues, ResolvePaymentIssue
from platform_core.billing.application.payment_events import HandlePaymentEvent
from platform_core.billing.application.payment_interfaces import SeatsChange
from platform_core.billing.application.payments import (
    CancelPendingSeats,
    ChangePaidSeats,
    GetOffers,
    OpenPaymentPortal,
    PlanOffer,
    SetRenewal,
    StartPlanCheckout,
)
from platform_core.billing.domain.packs import PackOffer
from platform_core.billing.domain.payments import PaymentIssue, PaymentIssueKind
from platform_core.billing.domain.plans import Plan
from platform_core.identity.public import CurrentUser, PlatformAdmin
from platform_core.workspaces.public import ACCESS_RESPONSES

PAYMENT_RESPONSES: dict[int | str, dict[str, Any]] = {
    **ACCESS_RESPONSES,
    409: {"description": "The current plan or subscription does not allow it"},
    502: {"description": "The payment provider did not answer (PAYMENT_PROVIDER_ERROR)"},
    503: {"description": "This cannot be paid online (PAYMENTS_UNAVAILABLE), or try again (PAYMENT_BUSY)"},
}


class PriceResponse(BaseModel):
    amount: int = Field(description="In the smallest unit of the currency, for example cents")
    currency: str


class PlanOfferResponse(BaseModel):
    plan: Plan
    price: PriceResponse = Field(description="For a month, and for one seat when is_per_seat is true")
    interviews_per_month: int
    is_per_seat: bool

    @classmethod
    def from_offer(cls, offer: PlanOffer) -> "PlanOfferResponse":
        return cls(
            plan=offer.plan,
            price=PriceResponse(amount=offer.price.amount, currency=offer.price.currency),
            interviews_per_month=offer.interviews_per_month,
            is_per_seat=offer.is_per_seat,
        )


class PackOfferResponse(BaseModel):
    code: str = Field(description="Send it to buy the pack")
    price: PriceResponse
    interviews: int
    valid_days: int = Field(description="From the payment")

    @classmethod
    def from_offer(cls, offer: PackOffer) -> "PackOfferResponse":
        return cls(
            code=offer.code,
            price=PriceResponse(amount=offer.price.amount, currency=offer.price.currency),
            interviews=offer.interviews,
            valid_days=offer.valid_days,
        )


class OffersResponse(BaseModel):
    plans: list[PlanOfferResponse] = Field(description="Empty while nothing can be paid online: offer a request")
    packs: list[PackOfferResponse] = Field(description="Extra interviews for a workspace with a plan in force")


class PlanCheckoutRequest(BaseModel):
    plan: Literal[Plan.PRO, Plan.TEAM]
    seats: int | None = Field(default=None, ge=1, le=10_000, description="Required for team, empty for pro")


class PackCheckoutRequest(BaseModel):
    code: str = Field(max_length=32)


class PaymentPageResponse(BaseModel):
    url: str = Field(description="A page of the payment provider. Open it in the same tab")


class SeatsChangeRequest(BaseModel):
    seats: int = Field(ge=1, le=10_000)


class SeatsChangeResponse(BaseModel):
    status: Literal["accepted", "pending"] = Field(description="Pending while the added seats wait for their payment")
    seats: int = Field(description="The current number, which an accepted change shows in the entitlements a bit later")
    pending_seats: int | None = Field(description="The number after the payment")
    pending_until: datetime | None = Field(description="The added seats are cancelled if they are not paid until then")
    pay_url: str | None = Field(description="A page of the payment provider where the added seats can be paid")

    @classmethod
    def from_change(cls, change: SeatsChange) -> "SeatsChangeResponse":
        found = change.subscription
        return cls(
            status="accepted" if found.pending_seats is None else "pending",
            seats=found.seats,
            pending_seats=found.pending_seats,
            pending_until=found.pending_until,
            pay_url=change.pay_url,
        )


class PaymentIssueResponse(BaseModel):
    id: UUID
    kind: PaymentIssueKind
    external_id: str = Field(description="The object of the payment provider")
    workspace_id: UUID | None
    details: dict[str, Any]
    created_at: datetime
    resolved_at: datetime | None
    resolved_by: UUID | None = Field(description="Empty when the problem disappeared by itself")

    @classmethod
    def from_issue(cls, issue: PaymentIssue) -> "PaymentIssueResponse":
        return cls(
            id=issue.id,
            kind=issue.kind,
            external_id=issue.external_id,
            workspace_id=issue.workspace_id,
            details=issue.details,
            created_at=issue.created_at,
            resolved_at=issue.resolved_at,
            resolved_by=issue.resolved_by,
        )


class PaymentIssuesResponse(BaseModel):
    issues: list[PaymentIssueResponse]
    total: int


def create_payment_router(
    get_offers: GetOffers,
    start_checkout: StartPlanCheckout,
    open_portal: OpenPaymentPortal,
    change_seats: ChangePaidSeats,
    cancel_seats: CancelPendingSeats,
    set_renewal: SetRenewal,
    start_pack_checkout: StartPackCheckout,
) -> APIRouter:
    """For the owner of the workspace and the admins of an organization."""
    router = APIRouter(prefix="/workspaces/{workspace_id}/billing", tags=["Payments"])

    @router.get("/offers", responses=ACCESS_RESPONSES)
    async def get_workspace_offers(workspace_id: UUID, user: CurrentUser) -> OffersResponse:
        offers = await get_offers(workspace_id, user.user_id)
        return OffersResponse(
            plans=[PlanOfferResponse.from_offer(item) for item in offers.plans],
            packs=[PackOfferResponse.from_offer(item) for item in offers.packs],
        )

    @router.post("/checkout", status_code=201, responses=PAYMENT_RESPONSES)
    async def create_checkout(workspace_id: UUID, user: CurrentUser, body: PlanCheckoutRequest) -> PaymentPageResponse:
        """Open a page to pay for a plan. The plan starts when the provider confirms the payment, not on the return."""
        return PaymentPageResponse(url=await start_checkout(workspace_id, user.user_id, body.plan, body.seats))

    @router.post("/packs/checkout", status_code=201, responses=PAYMENT_RESPONSES)
    async def create_pack_checkout(
        workspace_id: UUID, user: CurrentUser, body: PackCheckoutRequest
    ) -> PaymentPageResponse:
        """Open a page to pay for extra interviews. They appear when the provider confirms the payment."""
        return PaymentPageResponse(url=await start_pack_checkout(workspace_id, user.user_id, body.code))

    @router.post("/portal", status_code=201, responses=PAYMENT_RESPONSES)
    async def create_portal(workspace_id: UUID, user: CurrentUser) -> PaymentPageResponse:
        """Open a page with the cards and the invoices."""
        return PaymentPageResponse(url=await open_portal(workspace_id, user.user_id))

    @router.put(
        "/seats",
        status_code=202,
        responses={
            **PAYMENT_RESPONSES,
            402: {"description": "The payment failed, and the seats have not changed (SEATS_NOT_PAID)"},
        },
    )
    async def change_paid_seats(workspace_id: UUID, user: CurrentUser, body: SeatsChangeRequest) -> SeatsChangeResponse:
        """Added seats are charged at once and appear after the payment. Removed ones are not refunded.

        A change replaces the previous one that still waits for its payment.
        """
        return SeatsChangeResponse.from_change(await change_seats(workspace_id, user.user_id, body.seats))

    @router.delete("/seats/pending", status_code=202, responses=PAYMENT_RESPONSES)
    async def cancel_pending_seats(workspace_id: UUID, user: CurrentUser) -> None:
        """Give up the added seats that wait for their payment."""
        await cancel_seats(workspace_id, user.user_id)

    @router.put("/cancellation", status_code=202, responses=PAYMENT_RESPONSES)
    async def cancel_subscription(workspace_id: UUID, user: CurrentUser) -> None:
        """Stop the renewal. The plan works until the end of the paid month."""
        await set_renewal(workspace_id, user.user_id, renews=False)

    @router.delete("/cancellation", status_code=202, responses=PAYMENT_RESPONSES)
    async def resume_subscription(workspace_id: UUID, user: CurrentUser) -> None:
        """Take the cancellation back before the end of the paid month."""
        await set_renewal(workspace_id, user.user_id, renews=True)

    return router


def create_payment_webhook_router(handle_event: HandlePaymentEvent) -> APIRouter:
    router = APIRouter(prefix="/billing", tags=["Payments"])

    @router.post(
        "/webhook",
        status_code=204,
        responses={
            400: {"description": "The signature is wrong or too old (WEBHOOK_INVALID)"},
            502: PAYMENT_RESPONSES[502],
            503: PAYMENT_RESPONSES[503],
        },
    )
    async def receive_event(request: Request) -> None:
        """Only for the payment provider, which signs its messages. After an error it sends the message again."""
        await handle_event(await request.body(), request.headers)

    return router


def create_payment_admin_router(list_issues: ListPaymentIssues, resolve_issue: ResolvePaymentIssue) -> APIRouter:
    router = APIRouter(
        prefix="/billing/admin/payment-issues",
        tags=["Billing administration"],
        responses={401: {"description": "Not authenticated"}},
    )
    responses: dict[int | str, dict[str, Any]] = {403: {"description": "Only for the platform team"}}

    @router.get("", responses=responses)
    async def get_payment_issues(
        _: PlatformAdmin,
        is_open: bool | None = None,
        page: Annotated[int, Query(ge=1)] = 1,
        limit: Annotated[int, Query(ge=1, le=100)] = 30,
    ) -> PaymentIssuesResponse:
        """Return what has to be checked by hand, from the oldest one. Without ``is_open``, everything is included."""
        found, total = await list_issues(is_open=is_open, page=page, limit=limit)
        return PaymentIssuesResponse(issues=[PaymentIssueResponse.from_issue(item) for item in found], total=total)

    @router.post("/{issue_id}/resolve", responses={**responses, 404: {"description": "Not found"}})
    async def resolve(issue_id: UUID, admin: PlatformAdmin) -> PaymentIssueResponse:
        return PaymentIssueResponse.from_issue(await resolve_issue(issue_id, actor_user_id=admin.user_id))

    return router
