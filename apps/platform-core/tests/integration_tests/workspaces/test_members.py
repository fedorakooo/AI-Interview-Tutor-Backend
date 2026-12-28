from uuid import uuid4

from tests.integration_tests.workspaces.conftest import Workspaces


async def test_members_are_listed_for_managers(workspaces: Workspaces) -> None:
    owner = await workspaces.person("alice")
    acme = await workspaces.organization(owner)
    admin = await workspaces.join(acme, owner, "admin", "admin")
    member = await workspaces.join(acme, owner, "robin")
    for session in (owner, admin):
        listed = (await session.request("GET", f"/workspaces/{acme}/members")).json()
        assert [(item["email"], item["role"]) for item in listed] == [
            ("alice@example.com", "owner"),
            ("admin@example.com", "admin"),
            ("robin@example.com", "member"),
        ]
    assert (await member.request("GET", f"/workspaces/{acme}/members")).status_code == 403


async def test_removed_member_loses_the_access_on_the_next_request(workspaces: Workspaces) -> None:
    owner = await workspaces.person("alice")
    acme = await workspaces.organization(owner)
    admin = await workspaces.join(acme, owner, "admin", "admin")
    member = await workspaces.join(acme, owner, "robin")
    assert (await member.request("GET", f"/workspaces/{acme}")).status_code == 200

    assert (await admin.request("DELETE", f"/workspaces/{acme}/members/{member.user_id}")).status_code == 204
    # The token is the same.
    assert (await member.request("GET", f"/workspaces/{acme}")).status_code == 404
    assert (await owner.request("DELETE", f"/workspaces/{acme}/members/{member.user_id}")).status_code == 404
    assert (await workspaces.members(acme))[member.user_id] == ("member", "inactive")
    assert (await workspaces.audit(acme))[-1] == (
        "workspace.member_removed",
        admin.user_id,
        member.user_id,
        {"role": "member"},
    )
    # A new invitation brings the person back.
    await workspaces.enter(acme, owner, member, "admin")
    assert (await workspaces.members(acme))[member.user_id] == ("admin", "active")


async def test_admin_cannot_touch_admins(workspaces: Workspaces) -> None:
    owner = await workspaces.person("alice")
    acme = await workspaces.organization(owner)
    admin = await workspaces.join(acme, owner, "admin", "admin")
    other = await workspaces.join(acme, owner, "other", "admin")
    member = await workspaces.join(acme, owner, "robin")
    await workspaces.invite(acme, owner, "future@example.com", "admin")
    [invitation] = (await admin.request("GET", f"/workspaces/{acme}/invitations")).json()
    before = await workspaces.members(acme)

    url = f"/workspaces/{acme}"
    attempts = {
        "grant": await admin.request("PATCH", f"{url}/members/{member.user_id}", json={"role": "admin"}),
        "demote": await admin.request("PATCH", f"{url}/members/{other.user_id}", json={"role": "member"}),
        "remove": await admin.request("DELETE", f"{url}/members/{other.user_id}"),
        "remove themselves": await admin.request("DELETE", f"{url}/members/{admin.user_id}"),
        "remove the owner": await admin.request("DELETE", f"{url}/members/{owner.user_id}"),
        "invite": await admin.request("POST", f"{url}/invitations", json={"email": "x@example.com", "role": "admin"}),
        "revoke": await admin.request("DELETE", f"{url}/invitations/{invitation['id']}"),
        "transfer": await admin.request("POST", f"{url}/transfer-ownership", json={"user_id": str(admin.user_id)}),
    }
    assert {name: response.status_code for name, response in attempts.items()} == dict.fromkeys(attempts, 403)
    assert await workspaces.members(acme) == before


async def test_managers_cannot_touch_the_members_of_another_organization(workspaces: Workspaces) -> None:
    alice, bella = await workspaces.person("alice"), await workspaces.person("bella")
    first, second = await workspaces.organization(alice, "First"), await workspaces.organization(bella, "Second")
    robin = await workspaces.join(first, alice, "robin", "admin")
    clara = await workspaces.join(second, bella, "clara")
    before = {workspace_id: await workspaces.members(workspace_id) for workspace_id in (first, second)}

    answers = {}
    for manager in (alice, robin):
        for name, workspace_id in (("own", first), ("foreign", second)):
            for method, body in (("PATCH", {"role": "admin"}), ("DELETE", None)):
                url = f"/workspaces/{workspace_id}/members/{clara.user_id}"
                response = await manager.request(method, url, json=body)
                answers[manager.username, name, method] = (response.status_code, response.json()["code"])
    hidden, missing = (404, "WORKSPACE_NOT_FOUND"), (404, "MEMBER_NOT_FOUND")
    assert answers == {
        ("alice", "own", "PATCH"): missing,
        ("alice", "own", "DELETE"): missing,
        ("alice", "foreign", "PATCH"): hidden,
        ("alice", "foreign", "DELETE"): hidden,
        # Only the owner changes roles, so an admin learns nothing about the person.
        ("robin", "own", "PATCH"): (403, "WORKSPACE_ACCESS_DENIED"),
        ("robin", "own", "DELETE"): missing,
        ("robin", "foreign", "PATCH"): hidden,
        ("robin", "foreign", "DELETE"): hidden,
    }
    assert {workspace_id: await workspaces.members(workspace_id) for workspace_id in (first, second)} == before


async def test_a_member_cannot_change_the_organization(workspaces: Workspaces) -> None:
    owner = await workspaces.person("alice")
    acme = await workspaces.organization(owner)
    member = await workspaces.join(acme, owner, "robin")
    before = await workspaces.identity.query("SELECT * FROM workspaces ORDER BY id")
    for changes in ({"name": "Robin's"}, {"retention_days": 30}, {"personal_features_enabled": True}):
        response = await member.request("PATCH", f"/workspaces/{acme}", json=changes)
        assert response.status_code == 403, response.text
    assert await workspaces.identity.query("SELECT * FROM workspaces ORDER BY id") == before


async def test_a_member_cannot_change_or_remove_a_colleague(workspaces: Workspaces) -> None:
    owner = await workspaces.person("alice")
    acme = await workspaces.organization(owner)
    robin = await workspaces.join(acme, owner, "robin")
    carol = await workspaces.join(acme, owner, "carol")
    before = await workspaces.members(acme)
    url = f"/workspaces/{acme}/members/{carol.user_id}"
    for response in (
        await robin.request("PATCH", url, json={"role": "admin"}),
        await robin.request("DELETE", url),
    ):
        assert (response.status_code, response.json()["code"]) == (403, "WORKSPACE_ACCESS_DENIED")
    assert await workspaces.members(acme) == before


async def test_owner_changes_roles(workspaces: Workspaces) -> None:
    owner = await workspaces.person("alice")
    acme = await workspaces.organization(owner)
    robin = await workspaces.join(acme, owner, "robin")
    url = f"/workspaces/{acme}/members/{robin.user_id}"
    for former, role, status in (("member", "admin", 200), ("admin", "member", 403)):
        response = await owner.request("PATCH", url, json={"role": role})
        assert response.json() == {"user_id": str(robin.user_id), "role": role}
        assert (await robin.request("GET", f"/workspaces/{acme}/members")).status_code == status
        assert (await workspaces.audit(acme))[-1].details == {"from": former, "to": role}
    assert (await owner.request("PATCH", url, json={"role": "owner"})).status_code == 422
    missing = await owner.request("PATCH", f"/workspaces/{acme}/members/{uuid4()}", json={"role": "admin"})
    assert (missing.status_code, missing.json()["code"]) == (404, "MEMBER_NOT_FOUND")


async def test_owner_is_not_demoted_or_removed(workspaces: Workspaces) -> None:
    owner = await workspaces.person("alice")
    acme = await workspaces.organization(owner)
    url = f"/workspaces/{acme}/members/{owner.user_id}"
    for response in (
        await owner.request("PATCH", url, json={"role": "admin"}),
        await owner.request("DELETE", url),
    ):
        assert (response.status_code, response.json()["code"]) == (409, "OWNER_REQUIRED")
    assert await workspaces.members(acme) == {owner.user_id: ("owner", "active")}


async def test_transfer_leaves_one_owner(workspaces: Workspaces) -> None:
    owner = await workspaces.person("alice")
    acme = await workspaces.organization(owner)
    robin = await workspaces.join(acme, owner, "robin")
    url = f"/workspaces/{acme}/transfer-ownership"

    response = await owner.request("POST", url, json={"user_id": str(robin.user_id)})
    assert response.status_code == 200
    assert (response.json()["owner_user_id"], response.json()["role"]) == (str(robin.user_id), "admin")
    assert await workspaces.members(acme) == {owner.user_id: ("admin", "active"), robin.user_id: ("owner", "active")}
    assert (await owner.request("DELETE", f"/workspaces/{acme}")).status_code == 403
    assert (await workspaces.audit(acme))[-1] == (
        "workspace.ownership_transferred",
        owner.user_id,
        robin.user_id,
        {"former_owner_user_id": str(owner.user_id)},
    )
    assert (await robin.request("DELETE", f"/workspaces/{acme}/members/{owner.user_id}")).status_code == 204


async def test_ownership_goes_only_to_an_active_member(workspaces: Workspaces) -> None:
    owner, stranger = await workspaces.person("alice"), await workspaces.person("stranger")
    acme = await workspaces.organization(owner)
    former = await workspaces.join(acme, owner, "robin")
    await owner.request("DELETE", f"/workspaces/{acme}/members/{former.user_id}")
    for user_id in (stranger.user_id, former.user_id, uuid4()):
        response = await owner.request("POST", f"/workspaces/{acme}/transfer-ownership", json={"user_id": str(user_id)})
        assert (response.status_code, response.json()["code"]) == (404, "MEMBER_NOT_FOUND")
    # Nothing changes when the owner chooses themselves.
    response = await owner.request(
        "POST", f"/workspaces/{acme}/transfer-ownership", json={"user_id": str(owner.user_id)}
    )
    assert response.json()["role"] == "owner"
    assert (await workspaces.members(acme))[owner.user_id] == ("owner", "active")
