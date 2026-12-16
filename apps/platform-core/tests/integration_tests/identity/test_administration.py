from typing import Any

import pytest

from tests.integration_tests.identity.conftest import Identity


async def test_blocking_is_audited_with_the_actor(identity: Identity) -> None:
    admin, robin = await identity.sign_up("admin", role="ADMIN"), await identity.sign_up()
    for is_blocked in (True, True, False):
        response = await admin.request("PATCH", f"/user/{robin.user_id}", json={"is_blocked": is_blocked})
        assert response.status_code == 200
    assert await identity.audit() == [
        ("user.blocked", admin.user_id, robin.user_id, {}),
        ("user.unblocked", admin.user_id, robin.user_id, {}),
    ]


async def test_profile_change_is_audited_without_personal_data(identity: Identity) -> None:
    admin, robin = await identity.sign_up("admin", role="ADMIN"), await identity.sign_up()
    body = {"first_name": "Martin", "email": "martin@example.com", "second_name": "Иванова"}
    response = await admin.request("PATCH", f"/user/{robin.user_id}", json=body)
    assert (response.status_code, response.json()["email"]) == (200, "martin@example.com")
    details = {"fields": ["first_name", "email"]}
    assert await identity.audit() == [("user.updated", admin.user_id, robin.user_id, details)]


async def test_failed_change_is_not_audited(identity: Identity) -> None:
    admin, robin = await identity.sign_up("admin", role="ADMIN"), await identity.sign_up()
    body = {"email": "admin@example.com", "is_blocked": True}
    assert (await admin.request("PATCH", f"/user/{robin.user_id}", json=body)).status_code == 400
    assert await identity.audit() == []
    assert (await robin.request("GET", "/user/me/")).status_code == 200


async def test_subscription_tier_is_set_and_audited(identity: Identity) -> None:
    admin, robin = await identity.sign_up("admin", role="ADMIN"), await identity.sign_up()
    path = f"/billing/admin/set-tier/{robin.user_id}"
    response = await admin.request("POST", path, params={"tier": "pro"})
    assert (response.status_code, response.json()) == (200, {"detail": "Tier set to pro"})
    assert (await robin.request("GET", "/user/me/")).json()["subscription_tier"] == "pro"
    details = {"from": "free", "to": "pro"}
    assert await identity.audit() == [("user.tier_changed", admin.user_id, robin.user_id, details)]


@pytest.mark.parametrize(
    ("method", "path", "options", "detail"),
    [
        ("GET", "/user/{id}", {}, "User with ID {id} not found"),
        ("PATCH", "/user/{id}", {"json": {"is_blocked": True}}, "User with ID {id} not found"),
        ("POST", "/billing/admin/set-tier/{id}", {"params": {"tier": "pro"}}, "User not found"),
    ],
)
async def test_missing_user_is_not_found(
    identity: Identity, method: str, path: str, options: dict[str, Any], detail: str
) -> None:
    admin = await identity.sign_up("admin", role="ADMIN")
    missing = "00000000-0000-4000-8000-000000000001"
    response = await admin.request(method, path.format(id=missing), **options)
    assert (response.status_code, response.json()["detail"]) == (404, detail.format(id=missing))


async def test_users_are_filtered_sorted_and_paged(identity: Identity) -> None:
    admin = await identity.sign_up("admin", role="ADMIN")
    for username, second_name in (("alpha", "Petrov"), ("bravo", "Sidorov"), ("charlie", "Orlov")):
        await identity.sign_up(username, second_name=second_name, first_name="Alex")
    parameters = {"filter_by_name": "Alex", "sort_by": "second_name", "order_by": "DESC", "limit": 2}
    first = (await admin.request("GET", "/users", params=parameters)).json()
    second = (await admin.request("GET", "/users", params={**parameters, "page": 2})).json()
    assert (first["total"], second["total"]) == (3, 3)
    assert [item["username"] for item in first["users"] + second["users"]] == ["bravo", "alpha", "charlie"]
    assert "hashed_password" not in first["users"][0]
    one = await admin.request("GET", f"/user/{admin.user_id}")
    assert (one.status_code, one.json()["role"]) == (200, "ADMIN")


@pytest.mark.parametrize("parameters", [{"page": 0}, {"limit": 101}, {"filter_by_name": " "}, {"sort_by": "email"}])
async def test_wrong_filter_is_rejected(identity: Identity, parameters: dict[str, Any]) -> None:
    admin = await identity.sign_up("admin", role="ADMIN")
    assert (await admin.request("GET", "/users", params=parameters)).status_code == 422
