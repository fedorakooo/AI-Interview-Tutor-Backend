from uuid import UUID

import pytest
from sqlalchemy import select, update
from src.domain.value_objects.user_role import UserRole
from src.infrastructure.postgres.schemas.user import UserORM

from tests.integration_tests.test_db import engine

CHECKOUT_URL = "/api/v1/billing/checkout-session"


@pytest.fixture(autouse=True)
def stripe_disabled(monkeypatch):
    monkeypatch.delenv("STRIPE_SECRET_KEY", raising=False)
    monkeypatch.delenv("FEATURE_STRIPE_BILLING", raising=False)


async def _signup_and_login(test_client, user_data) -> tuple[dict[str, str], UUID]:
    signup_response = await test_client.post("/api/v1/auth/signup", json=user_data)
    assert signup_response.status_code == 201
    token_response = await test_client.post(
        "/api/v1/auth/token",
        data={"username": user_data["username"], "password": user_data["password"]},
    )
    assert token_response.status_code == 200
    return {"Authorization": f"Bearer {token_response.json()['access_token']}"}, UUID(signup_response.json()["id"])


async def _stored_tier(user_id: UUID) -> str:
    async with engine.connect() as conn:
        return (await conn.execute(select(UserORM.subscription_tier).where(UserORM.id == user_id))).scalar_one()


def _checkout_body(tier: str) -> dict[str, str]:
    return {"tier": tier, "success_url": "http://localhost/ok", "cancel_url": "http://localhost/cancel"}


@pytest.mark.asyncio
@pytest.mark.parametrize("tier", ["pro", "team"])
async def test_checkout_without_stripe_returns_503_and_keeps_tier(test_client, sample_user_data, tier):
    headers, user_id = await _signup_and_login(test_client, sample_user_data)

    response = await test_client.post(CHECKOUT_URL, json=_checkout_body(tier), headers=headers)

    assert await _stored_tier(user_id) == "free"
    assert response.status_code == 503
    assert response.json() == {"detail": "Billing is unavailable", "error_code": "BILLING_UNAVAILABLE"}


@pytest.mark.asyncio
async def test_checkout_does_not_reset_tier_granted_by_admin(test_client, sample_user_data):
    headers, user_id = await _signup_and_login(test_client, sample_user_data)
    async with engine.begin() as conn:
        await conn.execute(update(UserORM).where(UserORM.id == user_id).values(subscription_tier="team"))

    response = await test_client.post(CHECKOUT_URL, json=_checkout_body("free"), headers=headers)

    assert await _stored_tier(user_id) == "team"
    assert response.status_code == 503


@pytest.mark.asyncio
async def test_only_platform_admin_can_set_tier(test_client, sample_user_data):
    headers, user_id = await _signup_and_login(test_client, sample_user_data)
    url = f"/api/v1/billing/admin/set-tier/{user_id}"

    response = await test_client.post(url, params={"tier": "pro"}, headers=headers)
    assert response.status_code == 403
    assert await _stored_tier(user_id) == "free"

    async with engine.begin() as conn:
        await conn.execute(update(UserORM).where(UserORM.id == user_id).values(role=UserRole.ADMIN))

    response = await test_client.post(url, params={"tier": "pro"}, headers=headers)
    assert response.status_code == 200
    assert await _stored_tier(user_id) == "pro"
