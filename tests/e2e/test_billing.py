"""Platform Core owns the plans: the platform team assigns them, and the seats limit an organization."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import httpx
from api_client import ApiClient, absolute_url
from platform_admin import next_year, sign_up_platform_admin
from test_workspaces import create_organization

OLD_ENTITLEMENTS = "/api/v1/billing/entitlements"


def test_requested_plan_opens_the_seats_of_an_organization(api: ApiClient) -> None:
    (owner, token), admin_token = api.sign_up_verified(), sign_up_platform_admin(api)
    organization_id = create_organization(api, token, "Acme")
    url = f"/api/v1/workspaces/{organization_id}"
    body = {"email": "guest@example.com"}
    refused = api.call("POST", f"{url}/invitations", token=token, expect=409, json=body)
    assert refused["code"] == "PLAN_REQUIRED"

    request = api.call("POST", f"{url}/plan-requests", token=token, expect=201, json={"plan": "team"})
    assert api.call("POST", f"{url}/plan-requests", token=token, json={"plan": "team"}) == request
    requests_url = "/api/v1/billing/admin/plan-requests"
    api.call("GET", requests_url, token=token, expect=403)
    listed = api.call("GET", requests_url, token=admin_token, params={"status": "open", "limit": 100})
    [found] = [item for item in listed["plan_requests"] if item["id"] == request["id"]]
    assert (found["workspace_name"], found["owner_user_id"]) == ("Acme", owner["id"])
    terms = {"seats": 2, "period_end": next_year()}
    closed = api.call("POST", f"{requests_url}/{request['id']}/close", token=admin_token, json=terms)
    assert closed["status"] == "approved"

    # The owner takes one seat of two, so one of ten parallel invitations succeeds.
    def invite(number: int) -> httpx.Response:
        return httpx.post(
            absolute_url(f"{url}/invitations"),
            headers={"Authorization": f"Bearer {token}"},
            json={"email": f"guest{number}@example.com"},
            timeout=60,
            trust_env=False,
        )

    with ThreadPoolExecutor(10) as pool:
        responses = list(pool.map(invite, range(10)))
    assert Counter(response.status_code for response in responses) == {201: 1, 409: 9}
    assert {item.json()["code"] for item in responses if item.status_code == 409} == {"SEAT_LIMIT_REACHED"}

    plan_url = f"/api/v1/billing/admin/workspaces/{organization_id}/subscription"
    fewer = {"plan": "team", "seats": 1, "period_end": next_year()}
    assert api.call("PUT", plan_url, token=admin_token, expect=409, json=fewer)["code"] == "SEATS_TAKEN"
    entitlements = api.call("GET", f"{url}/billing/entitlements", token=token)
    assert (entitlements["plan"], entitlements["seats"]) == ("team", {"total": 2, "taken": 2})
    interviews = entitlements["interviews"]
    assert (interviews["limit"], interviews["is_monthly"]) == (40, True)
    assert entitlements["period_start"] < interviews["renews_at"] < entitlements["period_end"]
    assert entitlements["usage"] == {"interviews_used": 0, "interviews_reserved": 0}
    # The plan of the organization is not the plan of its owner.
    assert api.call("GET", OLD_ENTITLEMENTS, token=token)["tier"] == "free"


def test_old_routes_show_the_plan_of_the_personal_workspace(api: ApiClient) -> None:
    token, admin_token = api.log_in(api.sign_up()["username"])["access_token"], sign_up_platform_admin(api)
    assert api.call("GET", OLD_ENTITLEMENTS, token=token) == {
        "tier": "free",
        "limits": {"interviews_per_month": 3},
        "usage": {"interviews_per_month": 0},
    }
    checkout = {"tier": "pro", "success_url": "http://localhost/ok", "cancel_url": "http://localhost/cancel"}
    refused = api.call("POST", "/api/v1/billing/checkout-session", token=token, expect=503, json=checkout)
    assert refused["error_code"] == "BILLING_UNAVAILABLE"

    [personal] = api.call("GET", "/api/v1/workspaces", token=token)
    plan = {"plan": "pro", "period_end": next_year()}
    plan_url = f"/api/v1/billing/admin/workspaces/{personal['id']}/subscription"
    api.call("PUT", plan_url, token=token, expect=403, json=plan)
    api.call("PUT", plan_url, token=admin_token, json=plan)
    found = api.call("GET", OLD_ENTITLEMENTS, token=token)
    assert (found["tier"], found["limits"]) == ("pro", {"interviews_per_month": 30})
    # The old service reads the copy in the table of users.
    assert api.call("GET", "/api/v1/privacy/export", token=token)["user"]["subscription_tier"] == "pro"
