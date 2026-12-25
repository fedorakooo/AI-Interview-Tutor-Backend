from typing import Any

import pytest

from platform_core.identity.errors import UserNotFoundError
from platform_core.make_administrator import make_administrator
from tests.integration_tests.identity.conftest import Identity


async def test_blocking_is_audited_with_the_actor(identity: Identity) -> None:
    admin, robin = await identity.sign_up("admin", role="PLATFORM_ADMIN"), await identity.sign_up()
    for is_blocked in (True, True, False):
        response = await admin.request("PATCH", f"/user/{robin.user_id}", json={"is_blocked": is_blocked})
        assert response.status_code == 200
    assert await identity.audit() == [
        ("user.blocked", admin.user_id, robin.user_id, {}),
        ("user.unblocked", admin.user_id, robin.user_id, {}),
    ]


async def test_profile_change_is_audited_without_personal_data(identity: Identity) -> None:
    admin, robin = await identity.sign_up("admin", role="PLATFORM_ADMIN"), await identity.sign_up()
    body = {"first_name": "Martin", "email": "martin@example.com", "second_name": "Иванова"}
    response = await admin.request("PATCH", f"/user/{robin.user_id}", json=body)
    assert (response.status_code, response.json()["email"]) == (200, "martin@example.com")
    details = {"fields": ["first_name", "email"]}
    assert await identity.audit() == [("user.updated", admin.user_id, robin.user_id, details)]


async def test_failed_change_is_not_audited(identity: Identity) -> None:
    admin, robin = await identity.sign_up("admin", role="PLATFORM_ADMIN"), await identity.sign_up()
    body = {"email": "admin@example.com", "is_blocked": True}
    assert (await admin.request("PATCH", f"/user/{robin.user_id}", json=body)).status_code == 400
    assert await identity.audit() == []
    assert (await robin.request("GET", "/user/me/")).status_code == 200


@pytest.mark.parametrize(
    ("method", "path", "options", "detail"),
    [
        ("GET", "/user/{id}", {}, "User with ID {id} not found"),
        ("PATCH", "/user/{id}", {"json": {"is_blocked": True}}, "User with ID {id} not found"),
    ],
)
async def test_missing_user_is_not_found(
    identity: Identity, method: str, path: str, options: dict[str, Any], detail: str
) -> None:
    admin = await identity.sign_up("admin", role="PLATFORM_ADMIN")
    missing = "00000000-0000-4000-8000-000000000001"
    response = await admin.request(method, path.format(id=missing), **options)
    assert (response.status_code, response.json()["detail"]) == (404, detail.format(id=missing))


async def test_users_are_filtered_sorted_and_paged(identity: Identity) -> None:
    admin = await identity.sign_up("admin", role="PLATFORM_ADMIN")
    for username, second_name in (("alpha", "Petrov"), ("bravo", "Sidorov"), ("charlie", "Orlov")):
        await identity.sign_up(username, second_name=second_name, first_name="Alex")
    parameters = {"filter_by_name": "Alex", "sort_by": "second_name", "order_by": "DESC", "limit": 2}
    first = (await admin.request("GET", "/users", params=parameters)).json()
    second = (await admin.request("GET", "/users", params={**parameters, "page": 2})).json()
    assert (first["total"], second["total"]) == (3, 3)
    assert [item["username"] for item in first["users"] + second["users"]] == ["bravo", "alpha", "charlie"]
    assert "hashed_password" not in first["users"][0]
    one = await admin.request("GET", f"/user/{admin.user_id}")
    assert (one.status_code, one.json()["role"]) == (200, "PLATFORM_ADMIN")


@pytest.mark.parametrize("parameters", [{"page": 0}, {"limit": 101}, {"filter_by_name": " "}, {"sort_by": "email"}])
async def test_wrong_filter_is_rejected(identity: Identity, parameters: dict[str, Any]) -> None:
    admin = await identity.sign_up("admin", role="PLATFORM_ADMIN")
    assert (await admin.request("GET", "/users", params=parameters)).status_code == 422


async def test_command_makes_the_first_administrator(identity: Identity) -> None:
    robin = await identity.sign_up()
    assert (await robin.request("GET", "/users")).status_code == 403
    assert await make_administrator("robin")
    # The old tokens end, because they carry the old role.
    assert (await robin.request("GET", "/user/me/")).status_code == 401
    await robin.log_in()
    assert (await robin.request("GET", "/users")).status_code == 200
    details = {"source": "server_command"}
    assert await identity.audit() == [("user.made_administrator", robin.user_id, robin.user_id, details)]
    assert not await make_administrator("robin")
    with pytest.raises(UserNotFoundError):
        await make_administrator("nobody")
