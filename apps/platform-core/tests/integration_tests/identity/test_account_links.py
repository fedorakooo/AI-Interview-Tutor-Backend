import asyncio

import pytest
from jwt_handler.handlers import JWTTokenHandler

from tests.integration_tests.identity.conftest import NEW_PASSWORD, PASSWORD, Identity


async def test_password_reset_link_works_once_and_ends_the_sessions(identity: Identity) -> None:
    robin = await identity.sign_up()
    await identity.client.post("/api/v1/auth/reset-password", data={"email": "robin@example.com"})
    path = f"/api/v1/auth/reset-password/{await identity.last_link_token()}"
    body = {"new_password": NEW_PASSWORD}
    results = await asyncio.gather(*(identity.client.post(path, json=body) for _ in range(2)))
    assert sorted(item.status_code for item in results) == [200, 404]
    assert (await robin.request("GET", "/user/me/")).status_code == 401
    assert (await robin.refresh()).status_code == 401
    assert (await robin.try_log_in(PASSWORD)).status_code == 401
    assert (await robin.try_log_in(NEW_PASSWORD)).status_code == 200


async def test_password_reset_does_not_tell_whether_the_account_exists(identity: Identity) -> None:
    await identity.sign_up()
    blocked = await identity.sign_up("sparrow")
    await identity.query("UPDATE users SET is_blocked = true WHERE id = :id", id=blocked.user_id)
    for email in ("robin@example.com", "sparrow@example.com", "absent@example.com"):
        response = await identity.client.post("/api/v1/auth/reset-password", data={"email": email})
        assert response.status_code == 200
        assert response.json() == {"detail": "If the account exists, a reset email has been sent"}
    subjects = [(item["email"], item["subject"]) for item in await identity.emails()]
    assert subjects[2:] == [("robin@example.com", "Password Reset Request")]


async def test_email_is_verified_once_and_again_after_a_change(
    identity: Identity, token_handler: JWTTokenHandler
) -> None:
    robin = await identity.sign_up()
    path = f"/api/v1/auth/verify-email/{await identity.last_link_token()}"
    results = await asyncio.gather(*(identity.client.post(path) for _ in range(2)))
    assert sorted(item.status_code for item in results) == [200, 404]
    assert (await robin.request("GET", "/user/me/")).json()["is_email_verified"] is True

    changed = await robin.request("PATCH", "/user/me/", json={"email": "new@example.com"})
    assert (changed.status_code, changed.json()["is_email_verified"]) == (200, False)
    assert (await robin.request("GET", "/user/me/")).status_code == 401
    await robin.log_in()
    assert (await robin.request("POST", "/auth/verify-email")).json() == {"detail": "Verification email sent"}
    token = await identity.last_link_token()
    assert token_handler.decode_jwt(token)["username"] == "new@example.com"
    assert (await identity.client.post(f"/api/v1/auth/verify-email/{token}")).status_code == 200


async def test_links_die_with_the_address_even_when_it_returns(identity: Identity) -> None:
    robin = await identity.sign_up()
    verification = await identity.last_link_token()
    await identity.client.post("/api/v1/auth/reset-password", data={"email": "robin@example.com"})
    reset = await identity.last_link_token()
    for email in ("new@example.com", "robin@example.com"):
        assert (await robin.request("PATCH", "/user/me/", json={"email": email})).status_code == 200
        await robin.log_in()
        assert (await identity.client.post(f"/api/v1/auth/verify-email/{verification}")).status_code == 404
        body = {"new_password": NEW_PASSWORD}
        response = await identity.client.post(f"/api/v1/auth/reset-password/{reset}", json=body)
        assert (response.status_code, response.json()["detail"]) == (404, "Invalid or expired reset token")


@pytest.mark.parametrize(
    ("route", "kind", "other_kind"),
    [("reset-password", "PASSWORD_RESET", "EMAIL_VERIFY"), ("verify-email", "EMAIL_VERIFY", "PASSWORD_RESET")],
)
async def test_wrong_links_are_not_found(
    identity: Identity, token_handler: JWTTokenHandler, route: str, kind: str, other_kind: str
) -> None:
    robin = await identity.sign_up()
    claims = {"id": str(robin.user_id), "username": "robin@example.com", "auth_version": 0, "type": kind}
    tokens = ["garbage", robin.access_token]
    for changes, minutes in (({}, -1), ({"id": "1"}, 5), ({"type": other_kind}, 5)):
        tokens.append(token_handler.encode_jwt({**claims, **changes}, expire_minutes=minutes))  # type: ignore
    for token in tokens:
        response = await identity.client.post(f"/api/v1/auth/{route}/{token}", json={"new_password": NEW_PASSWORD})
        assert response.status_code == 404
