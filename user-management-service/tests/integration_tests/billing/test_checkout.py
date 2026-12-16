from uuid import UUID

import pytest
from sqlalchemy import select
from src.infrastructure.postgres.schemas.user import UserORM

from tests.integration_tests.test_db import engine

CHECKOUT_URL = "/api/v1/billing/checkout-session"


@pytest.fixture(autouse=True)
def stripe_disabled(monkeypatch):
    monkeypatch.delenv("STRIPE_SECRET_KEY", raising=False)
    monkeypatch.delenv("FEATURE_STRIPE_BILLING", raising=False)


async def _stored_tier(user_id: UUID) -> str:
    async with engine.connect() as conn:
        return (await conn.execute(select(UserORM.subscription_tier).where(UserORM.id == user_id))).scalar_one()


def _checkout_body(tier: str) -> dict[str, str]:
    return {"tier": tier, "success_url": "http://localhost/ok", "cancel_url": "http://localhost/cancel"}


@pytest.mark.asyncio
@pytest.mark.parametrize("tier", ["pro", "team"])
async def test_checkout_without_stripe_returns_503_and_keeps_tier(test_client, create_account, tier):
    account = await create_account()

    response = await test_client.post(CHECKOUT_URL, json=_checkout_body(tier), headers=account.headers)

    assert await _stored_tier(account.id) == "free"
    assert response.status_code == 503
    assert response.json() == {"detail": "Billing is unavailable", "error_code": "BILLING_UNAVAILABLE"}


@pytest.mark.asyncio
async def test_checkout_does_not_reset_tier_granted_by_admin(test_client, create_account):
    account = await create_account()
    await account.update(subscription_tier="team")

    response = await test_client.post(CHECKOUT_URL, json=_checkout_body("free"), headers=account.headers)

    assert await _stored_tier(account.id) == "team"
    assert response.status_code == 503
