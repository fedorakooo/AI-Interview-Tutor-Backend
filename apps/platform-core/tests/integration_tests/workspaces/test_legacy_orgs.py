"""TEMP(step-5.12): the old routes, and the copy that user-management-service reads."""

from uuid import UUID

import pytest

from tests.integration_tests.workspaces.conftest import Workspaces


async def test_old_routes_create_and_list_organizations(workspaces: Workspaces) -> None:
    owner = await workspaces.person("alice")
    created = await owner.request("POST", "/orgs", json={"name": "Acme"})
    assert created.status_code == 201
    organization = created.json()
    assert organization == {
        "org_id": organization["org_id"],
        "name": "Acme",
        "owner_user_id": str(owner.user_id),
        "plan": "free",
        "retention_days": 365,
    }
    newer = await workspaces.organization(owner, "Newer")
    listed = (await owner.request("GET", "/orgs/mine")).json()
    assert [item["org_id"] for item in listed] == [newer, organization["org_id"]]


async def test_old_routes_manage_members_and_keep_the_old_roles(workspaces: Workspaces) -> None:
    owner, robin = await workspaces.person("alice"), await workspaces.person("robin")
    acme = await workspaces.organization(owner)
    await workspaces.invite(acme, owner, "robin@example.com")
    url = f"/orgs/{acme}/members"

    added = await owner.request("POST", url, json={"email": "robin@example.com", "role": "hiring_manager"})
    assert (added.status_code, added.json()) == (201, {"user_id": str(robin.user_id), "role": "hiring_manager"})
    assert (await workspaces.members(acme))[robin.user_id] == ("member", "active")
    # The invitation would hold a second seat.
    assert (await owner.request("GET", f"/workspaces/{acme}/invitations")).json() == []
    # An unrelated change does not give a hiring manager the rights of a recruiter.
    await owner.request("PATCH", f"/workspaces/{acme}", json={"name": "Acme 2"})
    assert (await workspaces.legacy_members(acme))[robin.user_id] == ("hiring_manager", "active")

    for role, new_role in (("recruiter", "member"), ("admin", "admin"), ("hiring_manager", "member")):
        changed = await owner.request("PATCH", f"{url}/{robin.user_id}", json={"role": role})
        assert (changed.status_code, changed.json()["role"]) == (200, role)
        assert (await workspaces.members(acme))[robin.user_id] == (new_role, "active")
        assert (await workspaces.legacy_members(acme))[robin.user_id] == (role, "active")

    removed = await owner.request("DELETE", f"{url}/{robin.user_id}")
    assert (removed.status_code, removed.json()["role"]) == (200, "hiring_manager")
    assert (await workspaces.legacy_members(acme))[robin.user_id] == ("hiring_manager", "inactive")
    assert (await robin.request("GET", "/orgs/mine")).json() == []


async def test_old_routes_follow_the_new_rules(workspaces: Workspaces) -> None:
    owner, stranger = await workspaces.person("alice"), await workspaces.person("stranger")
    await workspaces.person("squatter", verified=False)
    acme = await workspaces.organization(owner)
    admin = await workspaces.join(acme, owner, "admin", "admin")
    member = await workspaces.join(acme, owner, "robin")
    url = f"/orgs/{acme}/members"

    for session, status in ((member, 403), (stranger, 404)):
        responses = [
            await session.request("POST", url, json={"email": "stranger@example.com"}),
            await session.request("PATCH", f"{url}/{admin.user_id}", json={"role": "recruiter"}),
            await session.request("DELETE", f"{url}/{admin.user_id}"),
        ]
        assert [response.status_code for response in responses] == [status] * 3
    body = {"email": "stranger@example.com", "role": "admin"}
    assert (await admin.request("POST", url, json=body)).status_code == 403
    assert (await owner.request("DELETE", f"{url}/{owner.user_id}")).status_code == 409
    assert (await owner.request("POST", url, json={"email": "robin@example.com"})).status_code == 409
    for email in ("missing@example.com", "squatter@example.com"):
        response = await owner.request("POST", url, json={"email": email})
        assert (response.status_code, response.json()["code"]) == (404, "MEMBER_NOT_FOUND")


@pytest.mark.parametrize(("role", "legacy_role"), [("admin", "admin"), ("member", "recruiter")])
async def test_new_routes_update_the_copy(workspaces: Workspaces, role: str, legacy_role: str) -> None:
    owner = await workspaces.person("alice")
    acme = await workspaces.organization(owner)
    robin = await workspaces.join(acme, owner, "robin", role)
    assert await workspaces.legacy_members(acme) == {
        owner.user_id: ("admin", "active"),
        robin.user_id: (legacy_role, "active"),
    }
    await owner.request("PATCH", f"/workspaces/{acme}", json={"name": "Renamed", "retention_days": 90})
    rows = await workspaces.identity.query(
        "SELECT name, retention_days, owner_user_id, plan FROM organizations WHERE id = :id", id=UUID(acme)
    )
    assert rows == [("Renamed", 90, owner.user_id, "free")]
    await owner.request("DELETE", f"/workspaces/{acme}/members/{robin.user_id}")
    assert (await workspaces.legacy_members(acme))[robin.user_id] == (legacy_role, "inactive")
