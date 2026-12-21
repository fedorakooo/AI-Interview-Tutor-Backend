"""TEMP(step-5.12): the routes that the current frontend calls."""

from enum import StrEnum

from fastapi import APIRouter
from pydantic import BaseModel, Field

from platform_core.billing.api.errors import BillingUnavailableError
from platform_core.billing.application.entitlements import GetEntitlements
from platform_core.billing.domain.plans import Plan
from platform_core.identity.public import CurrentUser

INTERVIEWS = "interviews_per_month"


class SubscriptionTier(StrEnum):
    FREE = "free"
    PRO = "pro"
    TEAM = "team"


class LegacyEntitlementsResponse(BaseModel):
    tier: SubscriptionTier
    limits: dict[str, int]
    usage: dict[str, int] = Field(description="Interviews of the current period that were started")


class CheckoutSessionRequest(BaseModel):
    tier: SubscriptionTier = SubscriptionTier.PRO
    success_url: str
    cancel_url: str


class CheckoutSessionResponse(BaseModel):
    checkout_url: str
    session_id: str


def create_legacy_billing_router(get_entitlements: GetEntitlements) -> APIRouter:
    router = APIRouter(prefix="/billing", tags=["Billing"], deprecated=True)

    @router.get("/entitlements")
    async def get_personal_entitlements(user: CurrentUser) -> LegacyEntitlementsResponse:
        """Return the plan of the personal workspace."""
        found = await get_entitlements.of_personal_workspace(user.user_id)
        is_pro = found.is_in_force and found.subscription.plan == Plan.PRO
        return LegacyEntitlementsResponse(
            tier=SubscriptionTier.PRO if is_pro else SubscriptionTier.FREE,
            limits={INTERVIEWS: found.interviews.limit},
            usage={INTERVIEWS: found.interviews.used},
        )

    @router.post("/checkout-session", responses={503: {"description": "Billing is unavailable (BILLING_UNAVAILABLE)"}})
    async def create_checkout_session(_: CurrentUser, body: CheckoutSessionRequest) -> CheckoutSessionResponse:
        """Online payments do not exist yet, so this route always answers 503."""
        raise BillingUnavailableError()

    return router
