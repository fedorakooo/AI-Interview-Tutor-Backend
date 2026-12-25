import asyncio
from typing import Any

import pytest
from jwt_handler.handlers import JWTTokenHandler

from tests.integration_tests.identity.conftest import Identity


async def test_login_refresh_and_logout_as_the_frontend_does_it(identity: Identity) -> None:
    robin = await identity.sign_up()
    login = await robin.try_log_in()
    assert login.json().keys() == {"access_token", "refresh_token", "auth_type", "token_type"}
    assert (login.json()["auth_type"], login.json()["token_type"]) == ("BEARER", "bearer")
    assert (await robin.request("GET", "/user/me/")).json()["username"] == "robin"

    refreshed = await robin.refresh()
    assert refreshed.status_code == 200
    robin.access_token = refreshed.json()["access_token"]
    assert (await robin.request("GET", "/user/me/")).status_code == 200

    form = {"refresh_token": refreshed.json()["refresh_token"]}
    for _ in range(2):
        logout = await identity.client.post("/api/v1/auth/logout", data=form)
        assert (logout.status_code, logout.json()) == (200, {"detail": "Logged out successfully"})
    assert (await robin.refresh(refreshed.json()["refresh_token"])).status_code == 401
    # Other sessions stay open.
    assert (await robin.refresh(login.json()["refresh_token"])).status_code == 200


async def test_wrong_name_and_wrong_password_look_the_same(
    identity: Identity, caplog: pytest.LogCaptureFixture
) -> None:
    robin = await identity.sign_up()
    wrong_password = await robin.try_log_in("Never-print-this-1")
    robin.username = "nobody"
    wrong_name = await robin.try_log_in()
    assert wrong_password.status_code == wrong_name.status_code == 401
    assert wrong_password.json() == wrong_name.json()
    assert wrong_name.json()["detail"] == "Invalid password or login"
    assert wrong_password.headers["WWW-Authenticate"] == "Bearer"
    assert str(robin.user_id) in caplog.text
    assert "Never-print-this-1" not in caplog.text


async def test_refresh_token_works_once_when_two_requests_race(identity: Identity) -> None:
    robin = await identity.sign_up()
    results = await asyncio.gather(robin.refresh(), robin.refresh())
    assert sorted(item.status_code for item in results) == [200, 401]


async def test_token_kinds_are_not_interchangeable(identity: Identity) -> None:
    admin = await identity.sign_up(role="PLATFORM_ADMIN")
    access_token, admin.access_token = admin.access_token, admin.refresh_token
    for method, path in (
        ("GET", "/user/me/"),
        ("DELETE", "/user/me/"),
        ("GET", "/users"),
        ("POST", "/auth/verify-email"),
        ("POST", "/auth/mfa/setup"),
    ):
        response = await admin.request(method, path)
        assert (response.status_code, response.json()["detail"]) == (401, "Invalid access token"), path
    assert (await admin.refresh(access_token)).status_code == 401
    logout = await identity.client.post("/api/v1/auth/logout", data={"refresh_token": access_token})
    assert logout.status_code == 401


def encode(handler: JWTTokenHandler, claims: dict[str, Any], minutes: float = 10) -> str:
    return handler.encode_jwt(claims, expire_minutes=minutes)  # type: ignore[arg-type]


async def test_request_without_a_usable_token_is_rejected(identity: Identity, token_handler: JWTTokenHandler) -> None:
    robin = await identity.sign_up()
    missing = await identity.client.get("/api/v1/user/me/")
    assert (missing.status_code, missing.json()["detail"]) == (401, "Not authenticated")
    claims = {"id": str(robin.user_id), "username": "robin", "role": "USER", "is_blocked": False, "type": "ACCESS"}
    for token, status, detail in (
        ("garbage", 401, "Token is invalid"),
        (encode(token_handler, claims, minutes=-1), 401, "Token has expired"),
        (encode(token_handler, {**claims, "id": "1"}), 401, "Invalid access token"),
        (encode(token_handler, {**claims, "auth_version": False}), 401, "Invalid access token"),
        (encode(token_handler, {**claims, "is_blocked": True}), 403, "User with username [robin] is blocked"),
    ):
        robin.access_token = token
        response = await robin.request("GET", "/user/me/")
        assert (response.status_code, response.json()["detail"]) == (status, detail)


@pytest.mark.parametrize("version", [{}, {"auth_version": 0}])
async def test_tokens_with_the_oldest_claims_still_work(
    identity: Identity, token_handler: JWTTokenHandler, version: dict[str, int]
) -> None:
    """The claims are written out, so a change of the format in Core fails here."""
    robin = await identity.sign_up()
    base = {"id": str(robin.user_id), "username": "robin", **version}
    robin.access_token = encode(token_handler, {**base, "role": "USER", "is_blocked": False, "type": "ACCESS"})
    robin.refresh_token = encode(token_handler, {**base, "type": "REFRESH"})
    assert (await robin.request("GET", "/user/me/")).status_code == 200
    assert (await robin.refresh()).status_code == 200


async def test_tokens_hold_only_these_claims(identity: Identity, token_handler: JWTTokenHandler) -> None:
    admin = await identity.sign_up(role="PLATFORM_ADMIN")
    base = {"id": str(admin.user_id), "username": "robin", "auth_version": 0}
    claims = [dict(token_handler.decode_jwt(token)) for token in (admin.access_token, admin.refresh_token)]
    for item in claims:
        assert item.pop("exp") and item.pop("iat") and item.pop("jti")
    assert claims == [
        {**base, "type": "ACCESS", "role": "PLATFORM_ADMIN", "is_blocked": False},
        {**base, "type": "REFRESH"},
    ]


async def test_tokens_from_before_the_new_role_names_require_a_new_login(
    identity: Identity, token_handler: JWTTokenHandler
) -> None:
    """The migration d0f2a4b6c8e1 renames ADMIN and raises ``auth_version`` of the platform administrators."""
    admin = await identity.sign_up(role="PLATFORM_ADMIN")
    base = {"id": str(admin.user_id), "username": "robin", "auth_version": 0}
    admin.access_token = encode(token_handler, {**base, "role": "ADMIN", "is_blocked": False, "type": "ACCESS"})
    admin.refresh_token = encode(token_handler, {**base, "type": "REFRESH"})
    await identity.query("UPDATE users SET auth_version = 1")

    assert (await admin.request("GET", "/users")).status_code == 401
    assert (await admin.refresh()).status_code == 401
    await admin.log_in()
    assert token_handler.decode_jwt(admin.access_token)["role"] == "PLATFORM_ADMIN"
    assert (await admin.request("GET", "/users")).status_code == 200
