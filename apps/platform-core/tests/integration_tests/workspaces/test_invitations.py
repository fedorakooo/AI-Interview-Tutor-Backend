from datetime import datetime, timedelta
from hashlib import sha256

from tests.integration_tests.workspaces.conftest import Workspaces


async def test_invitation_lasts_seven_days_and_only_the_email_has_its_token(workspaces: Workspaces) -> None:
    owner = await workspaces.person("alice")
    acme = await workspaces.organization(owner)
    url = f"/workspaces/{acme}/invitations"
    response = await owner.request("POST", url, json={"email": "Robin@Example.com"})
    created, token = response.json(), await workspaces.identity.last_link_token()
    assert token not in response.text
    email = (await workspaces.identity.emails())[-1]
    assert (email["to"], email["template"], email["category"]) == (
        "robin@example.com",
        "workspace_invitation",
        "service",
    )
    assert email["params"] == {
        "workspace_name": "Acme",
        "link": f"http://localhost:3000/workspace-invitation?token={token}",
    }
    [(expires_at,)] = await workspaces.identity.query(
        "SELECT secret_expires_at FROM outbox_messages WHERE body ->> 'template' = 'workspace_invitation'"
    )
    assert expires_at == datetime.fromisoformat(created["expires_at"])
    assert expires_at == datetime.fromisoformat(email["expires_at"])
    assert (created["email"], created["role"]) == ("robin@example.com", "member")
    lifetime = datetime.fromisoformat(created["expires_at"]) - datetime.fromisoformat(created["created_at"])
    assert lifetime == timedelta(days=7)

    assert (await owner.request("GET", url)).json() == [created]
    [stored] = await workspaces.identity.query("SELECT * FROM workspace_invitations")
    assert token not in str(stored)
    assert stored.token_hash == sha256(token.encode()).hexdigest()
    assert token not in str(await workspaces.audit(acme))
    assert "example.com" not in str(await workspaces.audit(acme)).lower()


async def test_invitee_joins_with_the_invited_role(workspaces: Workspaces) -> None:
    owner = await workspaces.person("alice")
    acme = await workspaces.organization(owner)
    # The case of an address does not matter.
    robin = await workspaces.person("robin", email="Robin@example.com")
    token = await workspaces.invite(acme, owner, "ROBIN@example.com", "admin")
    response = await robin.request("POST", f"/workspace-invitations/{token}/accept")
    assert response.status_code == 200
    assert (response.json()["id"], response.json()["role"]) == (acme, "admin")
    assert (await owner.request("GET", f"/workspaces/{acme}/invitations")).json() == []
    actions = [(row.action, row.details) for row in await workspaces.audit(acme)]
    assert actions[1:] == [
        ("workspace.invitation_created", {"role": "admin"}),
        ("workspace.invitation_accepted", {"role": "admin"}),
        ("workspace.member_joined", {"role": "admin"}),
    ]


async def test_invitation_works_once(workspaces: Workspaces) -> None:
    owner, robin = await workspaces.person("alice"), await workspaces.person("robin")
    acme = await workspaces.organization(owner)
    token = await workspaces.invite(acme, owner, "robin@example.com")
    url = f"/workspace-invitations/{token}/accept"
    assert (await robin.request("POST", url)).status_code == 200
    response = await robin.request("POST", url)
    assert (response.status_code, response.json()["code"]) == (409, "INVITATION_NOT_PENDING")
    # It does not bring a removed member back either.
    await owner.request("DELETE", f"/workspaces/{acme}/members/{robin.user_id}")
    assert (await robin.request("POST", url)).status_code == 409
    assert (await robin.request("GET", f"/workspaces/{acme}")).status_code == 404


async def test_late_invitation_is_refused_and_can_be_repeated(workspaces: Workspaces) -> None:
    owner, robin = await workspaces.person("alice"), await workspaces.person("robin")
    acme = await workspaces.organization(owner)
    token = await workspaces.invite(acme, owner, "robin@example.com")
    await workspaces.identity.query("UPDATE workspace_invitations SET expires_at = now()")
    for _ in range(2):
        response = await robin.request("POST", f"/workspace-invitations/{token}/accept")
        assert (response.status_code, response.json()["code"]) == (410, "INVITATION_EXPIRED")
        # The next attempt meets the final status, which the next invitation of the organization sets.
        await owner.request("POST", f"/workspaces/{acme}/invitations", json={"email": "other@example.com"})
        listed = (await owner.request("GET", f"/workspaces/{acme}/invitations")).json()
        assert [item["email"] for item in listed] == ["other@example.com"]
    assert robin.user_id not in await workspaces.members(acme)
    await workspaces.enter(acme, owner, robin)


async def test_only_the_verified_invited_address_is_accepted(workspaces: Workspaces) -> None:
    owner, stranger = await workspaces.person("alice"), await workspaces.person("stranger")
    robin = await workspaces.person("robin", verified=False)
    acme = await workspaces.organization(owner)
    url = f"/workspace-invitations/{await workspaces.invite(acme, owner, 'robin@example.com')}/accept"

    response = await stranger.request("POST", url)
    assert (response.status_code, response.json()["code"]) == (403, "INVITATION_EMAIL_MISMATCH")
    response = await robin.request("POST", url)
    assert (response.status_code, response.json()["code"]) == (403, "EMAIL_NOT_VERIFIED")
    assert await workspaces.members(acme) == {owner.user_id: ("owner", "active")}
    response = await robin.request("POST", "/workspace-invitations/unknown/accept")
    assert (response.status_code, response.json()["code"]) == (404, "INVITATION_NOT_FOUND")

    await workspaces.identity.query("UPDATE users SET is_email_verified = true WHERE id = :id", id=robin.user_id)
    assert (await robin.request("POST", url)).status_code == 200


async def test_revoked_invitation_is_refused(workspaces: Workspaces) -> None:
    owner, robin = await workspaces.person("alice"), await workspaces.person("robin")
    acme, other = await workspaces.organization(owner), await workspaces.organization(owner, "Other")
    admin = await workspaces.join(acme, owner, "admin", "admin")
    token = await workspaces.invite(acme, admin, "robin@example.com")
    [invitation] = (await admin.request("GET", f"/workspaces/{acme}/invitations")).json()

    # An invitation is not reachable through another organization.
    url = f"/invitations/{invitation['id']}"
    assert (await owner.request("DELETE", f"/workspaces/{other}{url}")).status_code == 404
    assert (await admin.request("DELETE", f"/workspaces/{acme}{url}")).status_code == 204
    assert (await admin.request("DELETE", f"/workspaces/{acme}{url}")).status_code == 409
    assert (await robin.request("POST", f"/workspace-invitations/{token}/accept")).status_code == 409
    assert (await workspaces.audit(acme))[-1][:2] == ("workspace.invitation_revoked", admin.user_id)


async def test_address_is_invited_once_and_never_when_it_belongs_to_a_member(workspaces: Workspaces) -> None:
    owner = await workspaces.person("alice")
    acme = await workspaces.organization(owner)
    member = await workspaces.join(acme, owner, "robin")
    await workspaces.invite(acme, owner, "guest@example.com")
    for email, code in (("GUEST@example.com", "INVITATION_ALREADY_EXISTS"), ("robin@example.com", "ALREADY_MEMBER")):
        response = await owner.request("POST", f"/workspaces/{acme}/invitations", json={"email": email})
        assert (response.status_code, response.json()["code"]) == (409, code)
    response = await member.request("POST", f"/workspaces/{acme}/invitations", json={"email": "x@example.com"})
    assert response.status_code == 403
    response = await owner.request(
        "POST", f"/workspaces/{acme}/invitations", json={"email": "x@example.com", "role": "owner"}
    )
    assert response.status_code == 422
