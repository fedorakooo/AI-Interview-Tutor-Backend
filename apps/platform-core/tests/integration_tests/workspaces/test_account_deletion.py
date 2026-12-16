from tests.integration_tests.workspaces.conftest import Workspaces


async def test_personal_workspace_and_memberships_end_with_the_account(workspaces: Workspaces) -> None:
    owner = await workspaces.person("alice")
    acme = await workspaces.organization(owner)
    robin = await workspaces.join(acme, owner, "robin", "admin")

    assert (await robin.request("DELETE", "/user/me/")).status_code == 204

    assert len(await workspaces.identity.query("SELECT 1 FROM workspaces WHERE kind = 'personal'")) == 1
    assert await workspaces.members(acme) == {owner.user_id: ("owner", "active")}
    assert await workspaces.legacy_members(acme) == {owner.user_id: ("admin", "active")}
    assert (await workspaces.audit(acme))[-1] == (
        "workspace.member_removed",
        robin.user_id,
        robin.user_id,
        {"role": "admin"},
    )


async def test_owner_of_an_organization_keeps_the_account_until_a_transfer(workspaces: Workspaces) -> None:
    owner, other = await workspaces.person("alice"), await workspaces.person("boris")
    acme, foreign = await workspaces.organization(owner), await workspaces.organization(other, "Foreign")
    await workspaces.enter(foreign, other, owner)
    robin = await workspaces.join(acme, owner, "robin")

    response = await owner.request("DELETE", "/user/me/")
    assert (response.status_code, response.json()["code"]) == (409, "USER_DELETION_CONFLICT")
    # Nothing is half deleted.
    names = {item["name"] for item in (await owner.request("GET", "/workspaces")).json()}
    assert names == {"Personal", "Acme", "Foreign"}

    await owner.request("POST", f"/workspaces/{acme}/transfer-ownership", json={"user_id": str(robin.user_id)})
    assert (await owner.request("DELETE", "/user/me/")).status_code == 204
    assert await workspaces.members(acme) == {robin.user_id: ("owner", "active")}


async def test_closed_organization_still_keeps_its_owner(workspaces: Workspaces) -> None:
    """Its data stays for 30 days, and only step 5.10 deletes it."""
    owner = await workspaces.person("alice")
    acme = await workspaces.organization(owner)
    await owner.request("DELETE", f"/workspaces/{acme}")
    assert (await owner.request("DELETE", "/user/me/")).status_code == 409
    assert (await owner.request("GET", "/user/me/")).status_code == 200
