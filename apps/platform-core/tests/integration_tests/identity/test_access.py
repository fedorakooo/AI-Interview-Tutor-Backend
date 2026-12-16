"""A change of the account acts on the next request, although the tokens are still valid."""

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from platform_core.identity.entities import PlatformRole
from platform_core.identity.unit_of_work import IdentityUnitOfWork
from tests.integration_tests.identity.conftest import NEW_PASSWORD, PASSWORD, Identity

ADMIN_ROUTES: list[tuple[str, str, dict[str, Any]]] = [
    ("GET", "/users", {}),
    ("GET", "/user/{id}", {}),
    ("PATCH", "/user/{id}", {"json": {"is_blocked": True}}),
    ("POST", "/billing/admin/set-tier/{id}", {"params": {"tier": "pro"}}),
    ("POST", "/auth/mfa/setup", {}),
    ("POST", "/auth/mfa/verify", {"json": {"code": "123456"}}),
]


async def test_blocking_ends_the_sessions_and_unblocking_does_not_restore_them(identity: Identity) -> None:
    admin, robin = await identity.sign_up("admin", role="ADMIN"), await identity.sign_up()
    assert (await robin.request("GET", "/user/me/")).status_code == 200
    blocked = await admin.request("PATCH", f"/user/{robin.user_id}", json={"is_blocked": True})
    assert (blocked.status_code, blocked.json()["is_blocked"]) == (200, True)
    for response in (await robin.request("GET", "/user/me/"), await robin.refresh(), await robin.try_log_in()):
        assert response.status_code == 403
        # The frontend looks for the word "blocked".
        assert response.json()["detail"] == "User with username [robin] is blocked"
    await admin.request("PATCH", f"/user/{robin.user_id}", json={"is_blocked": False})
    assert (await robin.request("GET", "/user/me/")).status_code == 401
    assert (await robin.refresh()).status_code == 401
    await robin.log_in()


async def test_role_change_acts_on_the_same_token(identity: Identity) -> None:
    robin = await identity.sign_up()
    assert (await robin.request("GET", "/users")).status_code == 403
    await identity.set_role(robin.user_id, "ADMIN")
    assert (await robin.request("GET", "/users")).status_code == 200
    await identity.set_role(robin.user_id, "USER")
    assert (await robin.request("GET", "/users")).status_code == 403


async def test_password_change_ends_the_sessions(identity: Identity) -> None:
    robin = await identity.sign_up()
    body = {"current_password": "Wrong-horse-9", "new_password": NEW_PASSWORD}
    assert (await robin.request("POST", "/auth/change-password", json=body)).status_code == 401
    assert (await robin.request("GET", "/user/me/")).status_code == 200
    body["current_password"] = PASSWORD
    changed = await robin.request("POST", "/auth/change-password", json=body)
    assert changed.status_code == 200
    assert changed.json() == {"detail": "Password updated successfully. Please sign in again"}
    assert (await robin.request("GET", "/user/me/")).status_code == 401
    assert (await robin.refresh()).status_code == 401
    assert (await robin.try_log_in(PASSWORD)).status_code == 401
    await robin.log_in(NEW_PASSWORD)
    assert (await robin.request("GET", "/user/me/")).status_code == 200


async def test_users_and_former_moderators_have_no_access_to_administration(identity: Identity) -> None:
    for username, role in (("robin", "USER"), ("sparrow", "MODERATOR")):
        session = await identity.sign_up(username, role=role)
        for method, path, options in ADMIN_ROUTES:
            response = await session.request(method, path.format(id=session.user_id), **options)
            assert (response.status_code, response.json()["detail"]) == (403, "Insufficient permissions"), path
    assert await identity.audit() == []


async def test_the_domain_knows_the_stored_administrator_as_platform_admin(
    identity: Identity, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    admin = await identity.sign_up(role="ADMIN")
    async with IdentityUnitOfWork(session_factory) as uow:
        user = await uow.users.get(admin.user_id)
        assert user is not None and user.role == PlatformRole.PLATFORM_ADMIN
        await uow.users.save(user)
    assert await identity.query("SELECT role::text FROM users") == [("ADMIN",)]
