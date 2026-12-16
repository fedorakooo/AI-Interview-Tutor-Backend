"""Platform Core owns the organizations, and the hiring flow of the old service follows its copy."""

from api_client import ApiClient
from platform_admin import give_team_plan, sign_up_platform_admin


def test_roles_are_independent_and_a_removal_acts_on_the_next_request(api: ApiClient) -> None:
    (_, alice_token), (_, bella_token) = api.sign_up_verified(), api.sign_up_verified()
    robin, token = api.sign_up_verified()
    [personal] = api.call("GET", "/api/v1/workspaces", token=token)
    assert (personal["kind"], personal["role"]) == ("personal", "owner")

    first = create_organization(api, alice_token, "First")
    second = create_organization(api, bella_token, "Second")
    admin_token = sign_up_platform_admin(api)
    for organization_id in (first, second):
        give_team_plan(api, admin_token, organization_id, seats=2)
    for organization_id in (first, second):
        for path in (f"/api/v1/workspaces/{organization_id}", f"/api/v1/organizations/{organization_id}/vacancies"):
            api.call("GET", path, token=token, expect=404)
    invite_and_accept(api, first, alice_token, robin["email"], token, "admin")
    invite_and_accept(api, second, bella_token, robin["email"], token, "member")

    listed = api.call("GET", "/api/v1/workspaces", token=token)
    assert {item["id"]: item["role"] for item in listed} == {personal["id"]: "owner", first: "admin", second: "member"}
    api.call("GET", f"/api/v1/workspaces/{first}/members", token=token)
    api.call("GET", f"/api/v1/workspaces/{second}/members", token=token, expect=403)

    # The same token works in both services until the removal, and stops in both at once.
    routes = (f"/api/v1/workspaces/{first}", f"/api/v1/organizations/{first}/vacancies")
    for route in routes:
        api.call("GET", route, token=token)
    api.call("DELETE", f"/api/v1/workspaces/{first}/members/{robin['id']}", token=alice_token, expect=204)
    for route in routes:
        api.call("GET", route, token=token, expect=404)
    api.call("GET", f"/api/v1/organizations/{second}/vacancies", token=token)

    api.call("DELETE", f"/api/v1/workspaces/{second}", token=bella_token, expect=204)
    for session in (token, bella_token):
        for route in (f"/api/v1/workspaces/{second}", f"/api/v1/organizations/{second}/vacancies"):
            api.call("GET", route, token=session, expect=404)


def create_organization(api: ApiClient, token: str, name: str) -> str:
    return api.call("POST", "/api/v1/workspaces", expect=201, token=token, json={"name": name})["id"]


def invite_and_accept(
    api: ApiClient, organization_id: str, owner_token: str, email: str, token: str, role: str
) -> None:
    invitation = api.call(
        "POST",
        f"/api/v1/workspaces/{organization_id}/invitations",
        expect=201,
        token=owner_token,
        json={"email": email, "role": role},
    )
    # The inviter does not see the token. It is only in the email.
    assert invitation.keys() == {"id", "email", "role", "created_at", "expires_at"}
    name = api.call("GET", f"/api/v1/workspaces/{organization_id}", token=owner_token)["name"]
    url = f"/api/v1/workspace-invitations/{api.wait_for_email_token(email, f'Invitation to {name}')}/accept"
    assert api.call("POST", url, token=token)["role"] == role
    api.call("POST", url, token=token, expect=409)
