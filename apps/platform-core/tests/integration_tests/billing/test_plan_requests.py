import asyncio
from collections import Counter
from datetime import UTC, datetime
from uuid import UUID

import pytest
from sqlalchemy.exc import IntegrityError

from platform_core.billing.domain.errors import UsageLimitExceededError
from tests.integration_tests.billing.conftest import NEXT_YEAR, Billing, Usage, answer

TERMS = {"period_end": NEXT_YEAR.isoformat()}


async def test_repeated_request_returns_the_open_one(billing: Billing) -> None:
    owner = await billing.person("alice")
    acme = await billing.organization(owner, seats=None)
    responses = await asyncio.gather(*(billing.request_plan(acme, owner, "team") for _ in range(5)))
    assert Counter(response.status_code for response in responses) == {201: 1, 200: 4}
    assert len({response.json()["id"] for response in responses}) == 1
    # A request for another plan is a different one.
    assert (await billing.request_plan(acme, owner, "team_pilot")).status_code == 201
    assert len(await billing.identity.query("SELECT id FROM plan_requests")) == 2
    requested = [row for row in await billing.audit(acme) if row.action == "billing.plan_requested"]
    assert [(row.actor_user_id, row.details["plan"]) for row in requested] == [
        (owner.user_id, "team"),
        (owner.user_id, "team_pilot"),
    ]


async def test_database_refuses_a_second_open_request(billing: Billing) -> None:
    owner = await billing.person("alice")
    await billing.request_plan(await billing.personal(owner), owner, "pro")
    with pytest.raises(IntegrityError, match="uq_plan_requests_open"):
        await billing.identity.query(
            "INSERT INTO plan_requests (id, workspace_id, requested_plan)"
            " SELECT gen_random_uuid(), workspace_id, requested_plan FROM plan_requests"
        )


async def test_only_the_owner_asks_for_a_plan_of_this_kind(billing: Billing) -> None:
    owner, stranger = await billing.person("alice"), await billing.person("stranger")
    acme = await billing.organization(owner)
    admin, member = await billing.join(acme, owner, "boris", "admin"), await billing.join(acme, owner, "robin")
    for session, status in ((admin, 403), (member, 403), (stranger, 404)):
        assert (await billing.request_plan(acme, session, "team")).status_code == status
    assert answer(await billing.request_plan(acme, owner, "pro")) == (409, "PLAN_NOT_AVAILABLE")
    personal = await billing.personal(owner)
    assert answer(await billing.request_plan(personal, owner, "team")) == (409, "PLAN_NOT_AVAILABLE")
    assert answer(await billing.request_plan(personal, owner, "trial")) == (422, "VALIDATION_ERROR")


async def test_administrator_closes_a_request_with_its_plan(billing: Billing) -> None:
    owner = await billing.person("alice")
    acme, personal = await billing.organization(owner, seats=None), await billing.personal(owner)
    first = (await billing.request_plan(personal, owner, "pro")).json()
    second = (await billing.request_plan(acme, owner, "team")).json()
    url = "/billing/admin/plan-requests"
    listed = (await billing.admin.request("GET", url, params={"status": "open"})).json()
    assert listed["total"] == 2
    assert [(item["id"], item["workspace_kind"], item["workspace_name"]) for item in listed["plan_requests"]] == [
        (first["id"], "personal", "Personal"),
        (second["id"], "organization", "Acme"),
    ]
    assert {item["owner_user_id"] for item in listed["plan_requests"]} == {str(owner.user_id)}
    page = (await billing.admin.request("GET", url, params={"page": 2, "limit": 1})).json()
    assert (page["total"], [item["id"] for item in page["plan_requests"]]) == (2, [second["id"]])

    # Wrong terms leave the request open.
    close = f"{url}/{second['id']}/close"
    assert answer(await billing.admin.request("POST", close, json=TERMS)) == (422, "PLAN_TERMS_INVALID")
    closed = await billing.admin.request("POST", close, json={"seats": 4, **TERMS})
    assert closed.status_code == 200, closed.text
    assert (closed.json()["status"], closed.json()["resolved_by"]) == ("approved", str(billing.admin.user_id))
    found = await billing.entitlements(acme, owner)
    assert (found["plan"], found["seats"]["total"]) == ("team", 4)
    actions = [(row.action, row.actor_user_id) for row in await billing.audit(acme)][-2:]
    assert actions == [
        ("billing.plan_request_approved", billing.admin.user_id),
        ("billing.plan_assigned", billing.admin.user_id),
    ]
    listed = (await billing.admin.request("GET", url, params={"status": "open"})).json()
    assert [item["id"] for item in listed["plan_requests"]] == [first["id"]]
    # The same plan can be asked for again after the answer.
    assert (await billing.request_plan(acme, owner, "team")).status_code == 201


async def test_requested_pro_reaches_the_administrator_and_gives_30_interviews(billing: Billing, usage: Usage) -> None:
    robin = await billing.person("robin")
    personal = await billing.personal(robin)
    await usage.use(personal, 3)
    with pytest.raises(UsageLimitExceededError):
        await usage.reserve(personal)

    requested = await billing.request_plan(personal, robin, "pro")
    assert requested.status_code == 201, requested.text
    # Only an administrator of the platform sees and closes it.
    url = "/billing/admin/plan-requests"
    close = f"{url}/{requested.json()['id']}/close"
    assert (await robin.request("GET", url)).status_code == 403
    assert (await robin.request("POST", close, json=TERMS)).status_code == 403
    [listed] = (await billing.admin.request("GET", url, params={"status": "open"})).json()["plan_requests"]
    assert (listed["id"], listed["workspace_id"], listed["requested_plan"], listed["owner_user_id"]) == (
        requested.json()["id"],
        personal,
        "pro",
        str(robin.user_id),
    )
    closed = await billing.admin.request("POST", close, json=TERMS)
    assert (closed.status_code, closed.json()["status"]) == (200, "approved")

    found = await billing.entitlements(personal, robin)
    assert (found["plan"], found["interviews"]["limit"], found["interviews"]["is_monthly"]) == ("pro", 30, True)
    # The used trial does not reduce the new limit.
    assert found["usage"] == {"interviews_used": 0, "interviews_reserved": 0}
    usage.now = datetime.now(UTC)
    await usage.use(personal, 30)
    with pytest.raises(UsageLimitExceededError):
        await usage.reserve(personal)


async def test_request_is_closed_once(billing: Billing) -> None:
    owner = await billing.person("alice")
    personal = await billing.personal(owner)
    request = (await billing.request_plan(personal, owner, "pro")).json()
    url = f"/billing/admin/plan-requests/{request['id']}/close"
    responses = await asyncio.gather(*(billing.admin.request("POST", url, json=TERMS) for _ in range(4)))
    assert Counter(response.status_code for response in responses) == {200: 1, 409: 3}
    codes = {response.json()["code"] for response in responses if response.status_code == 409}
    assert codes == {"PLAN_REQUEST_NOT_OPEN"}
    assert [row.action for row in await billing.audit(personal)].count("billing.plan_assigned") == 1
    missing = "/billing/admin/plan-requests/00000000-0000-4000-8000-000000000001/close"
    assert answer(await billing.admin.request("POST", missing, json=TERMS)) == (404, "PLAN_REQUEST_NOT_FOUND")


async def test_closed_organization_leaves_no_open_request(billing: Billing) -> None:
    owner = await billing.person("alice")
    acme = await billing.organization(owner, seats=None)
    await billing.request_plan(acme, owner, "team")
    await owner.request("DELETE", f"/workspaces/{acme}")
    rows = await billing.identity.query("SELECT workspace_id, status, resolved_by FROM plan_requests")
    assert rows == [(UUID(acme), "cancelled", owner.user_id)]
    listed = (await billing.admin.request("GET", "/billing/admin/plan-requests")).json()
    assert [item["status"] for item in listed["plan_requests"]] == ["cancelled"]


async def test_account_deletion_removes_the_plan_and_the_requests(billing: Billing) -> None:
    owner = await billing.person("alice")
    personal = await billing.personal(owner)
    await billing.request_plan(personal, owner, "pro")
    deleted, assigned = await asyncio.gather(owner.request("DELETE", "/user/me/"), billing.assign(personal, "pro"))
    assert (deleted.status_code, assigned.status_code) in {(204, 200), (204, 404)}
    for table in ("plan_requests", "subscriptions"):
        rows = await billing.identity.query(f"SELECT 1 FROM {table} WHERE workspace_id = :id", id=UUID(personal))
        assert rows == []
