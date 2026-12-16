"""Platform Core changes the accounts, and this service must notice it on the next request."""

import pytest
from jwt_handler.generators import RefreshTokenGenerator
from src.api.dependencies.auth import get_token_handler
from src.domain.value_objects.user_role import UserRole

EXPORT, FLAGS = "/api/v1/privacy/export", "/api/v1/admin/ops/feature-flags"

pytestmark = pytest.mark.asyncio


async def test_blocked_account_is_rejected(test_client, create_account):
    account = await create_account()
    assert (await test_client.get(EXPORT, headers=account.headers)).status_code == 200
    await account.update(is_blocked=True, auth_version=1)
    assert (await test_client.get(EXPORT, headers=account.headers)).status_code == 403
    await account.update(is_blocked=False, auth_version=2)
    assert (await test_client.get(EXPORT, headers=account.headers)).status_code == 401


async def test_password_change_ends_the_session(test_client, create_account):
    account = await create_account()
    await account.update(hashed_password="changed", auth_version=1)
    assert (await test_client.get(EXPORT, headers=account.headers)).status_code == 401


async def test_role_change_acts_on_the_same_token(test_client, create_account):
    account = await create_account()
    for role, status in ((UserRole.USER, 403), (UserRole.ADMIN, 200), (UserRole.USER, 403)):
        await account.update(role=role)
        assert (await test_client.get(FLAGS, headers=account.headers)).status_code == status


async def test_refresh_token_is_not_an_access_token(test_client, create_account):
    account = await create_account()
    token = RefreshTokenGenerator(get_token_handler()).generate_refresh_token(str(account.id), "recruiter")
    response = await test_client.get(EXPORT, headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 401


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/auth/signup"),
        ("POST", "/auth/token"),
        ("POST", "/auth/refresh"),
        ("GET", "/auth/oauth/google"),
        ("GET", "/user/me/"),
        ("DELETE", "/user/me/"),
        ("GET", "/users"),
        ("GET", "/billing/entitlements"),
        ("POST", "/billing/checkout-session"),
        ("POST", "/billing/webhook"),
        ("POST", "/billing/admin/set-tier/00000000-0000-4000-8000-000000000001"),
        ("POST", "/orgs"),
        ("GET", "/orgs/mine"),
        ("POST", "/orgs/00000000-0000-4000-8000-000000000001/members"),
        ("POST", "/growth/waitlist"),
        ("POST", "/growth/referral"),
    ],
)
async def test_moved_and_closed_routes_are_gone(test_client, method, path):
    assert (await test_client.request(method, f"/api/v1{path}")).status_code == 404
