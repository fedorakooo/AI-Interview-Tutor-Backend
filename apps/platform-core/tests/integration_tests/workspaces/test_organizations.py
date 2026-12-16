from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy.exc import IntegrityError

from tests.integration_tests.workspaces.conftest import Workspaces


async def test_registration_creates_one_personal_workspace(workspaces: Workspaces) -> None:
    robin = await workspaces.person("robin")
    [personal] = (await robin.request("GET", "/workspaces")).json()
    expected = {
        "kind": "personal",
        "role": "owner",
        "owner_user_id": str(robin.user_id),
        "retention_days": None,
        "personal_features_enabled": True,
    }
    assert personal.items() >= expected.items()
    assert await workspaces.members(personal["id"]) == {robin.user_id: ("owner", "active")}
    # The hiring flow knows only organizations.
    assert await workspaces.identity.query("SELECT id FROM organizations") == []


async def test_database_refuses_a_second_personal_workspace(workspaces: Workspaces) -> None:
    robin = await workspaces.person("robin")
    with pytest.raises(IntegrityError, match="uq_workspaces_personal_owner"):
        await workspaces.identity.query(
            "INSERT INTO workspaces (id, kind, name, owner_user_id) VALUES (:id, 'personal', 'Second', :owner)",
            id=uuid4(),
            owner=robin.user_id,
        )


async def test_creator_owns_the_organization(workspaces: Workspaces) -> None:
    robin = await workspaces.person("robin")
    response = await robin.request("POST", "/workspaces", json={"name": "  Acme  "})
    assert response.status_code == 201
    created = response.json()
    expected = {
        "kind": "organization",
        "name": "Acme",
        "role": "owner",
        "retention_days": 365,
        "personal_features_enabled": False,
    }
    assert created.items() >= expected.items()
    assert (await robin.request("GET", f"/workspaces/{created['id']}")).json() == created
    assert [item["kind"] for item in (await robin.request("GET", "/workspaces")).json()] == ["personal", "organization"]
    created_id = UUID(created["id"])
    assert await workspaces.audit(created["id"]) == [("workspace.created", robin.user_id, created_id, {})]


@pytest.mark.parametrize("name", ["", " A ", "A" * 121])
async def test_wrong_name_is_rejected(workspaces: Workspaces, name: str) -> None:
    robin = await workspaces.person("robin")
    assert (await robin.request("POST", "/workspaces", json={"name": name})).status_code == 422


async def test_rights_in_two_organizations_are_independent(workspaces: Workspaces) -> None:
    owner_a, owner_b, robin = [await workspaces.person(name) for name in ("alice", "bella", "robin")]
    first, second = await workspaces.organization(owner_a, "First"), await workspaces.organization(owner_b, "Second")
    await workspaces.enter(first, owner_a, robin, "admin")
    await workspaces.enter(second, owner_b, robin, "member")

    mine = (await robin.request("GET", "/workspaces")).json()
    assert {item["id"]: item["role"] for item in mine if item["kind"] == "organization"} == {
        first: "admin",
        second: "member",
    }
    for workspace_id, status in ((first, 200), (second, 403)):
        assert (await robin.request("GET", f"/workspaces/{workspace_id}/members")).status_code == status
        renamed = await robin.request("PATCH", f"/workspaces/{workspace_id}", json={"name": "Renamed"})
        assert renamed.status_code == status


async def test_every_route_hides_a_foreign_workspace(workspaces: Workspaces) -> None:
    owner, stranger = await workspaces.person("alice"), await workspaces.person("robin")
    acme = await workspaces.organization(owner)
    personal = (await owner.request("GET", "/workspaces")).json()[0]["id"]
    body = {"name": "Mine", "role": "admin", "email": "robin@example.com", "user_id": str(stranger.user_id)}
    routes = [
        ("GET", ""),
        ("PATCH", ""),
        ("DELETE", ""),
        ("GET", "/members"),
        ("PATCH", f"/members/{owner.user_id}"),
        ("DELETE", f"/members/{owner.user_id}"),
        ("POST", "/transfer-ownership"),
        ("GET", "/invitations"),
        ("POST", "/invitations"),
        ("DELETE", f"/invitations/{uuid4()}"),
    ]
    for workspace_id in (acme, personal, str(uuid4())):
        for method, path in routes:
            options = {"json": body} if method in {"PATCH", "POST"} else {}
            response = await stranger.request(method, f"/workspaces/{workspace_id}{path}", **options)
            assert (response.status_code, response.json()["code"]) == (404, "WORKSPACE_NOT_FOUND"), (method, path)


async def test_requests_need_an_account(workspaces: Workspaces) -> None:
    response = await workspaces.identity.client.get("/api/v1/workspaces")
    assert response.status_code == 401


async def test_settings_are_changed_and_recorded(workspaces: Workspaces) -> None:
    owner = await workspaces.person("alice")
    acme = await workspaces.organization(owner)
    changes = {"name": "Acme 2", "retention_days": 90, "personal_features_enabled": True}
    response = await owner.request("PATCH", f"/workspaces/{acme}", json=changes)
    assert response.status_code == 200
    assert response.json().items() >= changes.items()
    # The same values again change nothing.
    await owner.request("PATCH", f"/workspaces/{acme}", json=changes)
    records = [(row.action, row.details) for row in await workspaces.audit(acme)]
    assert records == [("workspace.created", {}), ("workspace.updated", {"fields": list(changes)})]
    for days in (0, 29, 3651):
        response = await owner.request("PATCH", f"/workspaces/{acme}", json={"retention_days": days})
        assert response.status_code == 422


async def test_personal_workspace_is_only_renamed(workspaces: Workspaces) -> None:
    robin = await workspaces.person("robin")
    url = f"/workspaces/{(await robin.request('GET', '/workspaces')).json()[0]['id']}"
    assert (await robin.request("PATCH", url, json={"name": "Training"})).json()["name"] == "Training"
    response = await robin.request("PATCH", url, json={"retention_days": 90})
    assert (response.status_code, response.json()["code"]) == (409, "PERSONAL_WORKSPACE_SETTING")
    forbidden = [
        await robin.request("DELETE", url),
        await robin.request("POST", f"{url}/transfer-ownership", json={"user_id": str(robin.user_id)}),
        await robin.request("POST", f"{url}/invitations", json={"email": "guest@example.com"}),
        await robin.request("DELETE", f"{url}/members/{robin.user_id}"),
    ]
    assert [response.status_code for response in forbidden] == [403] * 4


async def test_closed_organization_is_unavailable_at_once(workspaces: Workspaces) -> None:
    owner = await workspaces.person("alice")
    acme = await workspaces.organization(owner)
    admin = await workspaces.join(acme, owner, "admin", "admin")
    guest = await workspaces.person("guest")
    token = await workspaces.invite(acme, owner, "guest@example.com")

    assert (await admin.request("DELETE", f"/workspaces/{acme}")).status_code == 403
    assert (await admin.request("GET", f"/workspaces/{acme}")).status_code == 200
    response = await owner.request("DELETE", f"/workspaces/{acme}")
    assert (response.status_code, response.content) == (204, b"")

    for session in (owner, admin):
        assert (await session.request("GET", f"/workspaces/{acme}")).status_code == 404
        assert [item["kind"] for item in (await session.request("GET", "/workspaces")).json()] == ["personal"]
    assert (await guest.request("POST", f"/workspace-invitations/{token}/accept")).status_code == 404
    [closed] = await workspaces.identity.query("SELECT status, closed_at FROM workspaces WHERE id = :id", id=UUID(acme))
    assert closed.status == "closed"
    assert abs((datetime.now(UTC) - closed.closed_at).total_seconds()) < 60
    assert (await workspaces.audit(acme))[-1][:2] == ("workspace.closed", owner.user_id)
    assert set((await workspaces.legacy_members(acme)).values()) == {("admin", "inactive")}
