"""Billing & entitlements API (Stripe-ready; checkout is unavailable without Stripe keys)."""

from __future__ import annotations

import os
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from jwt_handler.value_objects import AccessTokenPayload
from shared_models.billing.entitlements import (
    CheckoutSessionRequest,
    CheckoutSessionResponse,
    Entitlements,
    SubscriptionTier,
)

from src.api.dependencies.database import get_unit_of_work
from src.api.security import require_authenticated
from src.domain.exceptions.billing_errors import BillingUnavailableError
from src.domain.interfaces.database.uow import IUnitOfWork

router = APIRouter(prefix="/billing", tags=["Billing"])


def _stripe_enabled() -> bool:
    return bool(os.getenv("STRIPE_SECRET_KEY")) and os.getenv("FEATURE_STRIPE_BILLING", "false").lower() in {
        "1",
        "true",
        "yes",
    }


@router.get("/entitlements", response_model=Entitlements)
async def get_entitlements(
    payload: Annotated[AccessTokenPayload, Depends(require_authenticated)],
    uow: Annotated[IUnitOfWork, Depends(get_unit_of_work)],
) -> Entitlements:
    async with uow:
        user = await uow.user_repository.get_by_id(UUID(payload["id"]))
    # An authenticated token whose account was deleted must not silently
    # receive free-plan access.
    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Account unavailable")
    return Entitlements.for_tier(user.subscription_tier)


@router.post(
    "/checkout-session",
    response_model=CheckoutSessionResponse,
    responses={
        status.HTTP_503_SERVICE_UNAVAILABLE: {"description": "Billing is unavailable (BILLING_UNAVAILABLE)"},
    },
)
async def create_checkout_session(
    body: CheckoutSessionRequest,
    payload: Annotated[AccessTokenPayload, Depends(require_authenticated)],
) -> CheckoutSessionResponse:
    user_id = payload["id"]

    if _stripe_enabled():
        try:
            import stripe

            stripe.api_key = os.environ["STRIPE_SECRET_KEY"]
            price_map = {
                SubscriptionTier.PRO: os.getenv("STRIPE_PRICE_PRO"),
                SubscriptionTier.TEAM: os.getenv("STRIPE_PRICE_TEAM"),
            }
            price_id = price_map.get(body.tier)
            if not price_id:
                raise HTTPException(status_code=400, detail="Price not configured for tier")
            session = stripe.checkout.Session.create(
                mode="subscription",
                success_url=body.success_url,
                cancel_url=body.cancel_url,
                line_items=[{"price": price_id, "quantity": 1}],
                client_reference_id=user_id,
                metadata={"tier": body.tier.value},
            )
            return CheckoutSessionResponse(checkout_url=session.url, session_id=session.id)
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Stripe error: {exc}") from exc

    raise BillingUnavailableError()


@router.post("/webhook")
async def stripe_webhook() -> dict[str, str]:
    """Placeholder Stripe webhook endpoint — wire signature verification in production."""
    return {"detail": "ok"}
