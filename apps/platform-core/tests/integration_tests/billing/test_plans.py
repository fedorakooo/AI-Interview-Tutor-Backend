from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy.exc import IntegrityError

from platform_core.config import Settings
from platform_core.main import create_app
from tests.integration_tests.billing.conftest import NEXT_YEAR, Billing, answer


async def test_every_workspace_gets_its_subscription(billing: Billing) -> None:
    alice = await billing.person("alice")
    acme = await billing.organization(alice, seats=None)
    personal = (await alice.request("GET", "/workspaces")).json()[0]
    usage = {"interviews_used": 0, "interviews_reserved": 0}
    assert await billing.entitlements(personal["id"], alice) == {
        "plan": "trial",
        "status": "active",
        "period_start": personal["created_at"],
        "period_end": None,
        "seats": {"total": 1, "taken": 1},
        "interviews": {"limit": 3, "is_monthly": False, "renews_at": None, "needs_verified_email": False},
        "usage": usage,
        "quizzes": {"limit": 1, "used": 0},
        "packs": [],
        "payment": None,
    }
    assert await billing.entitlements(acme, alice) == {
        "plan": None,
        "status": "inactive",
        "period_start": None,
        "period_end": None,
        "seats": {"total": 0, "taken": 1},
        "interviews": {"limit": 0, "is_monthly": False, "renews_at": None, "needs_verified_email": False},
        "usage": usage,
        "quizzes": {"limit": 0, "used": 0},
        "packs": [],
        "payment": None,
    }


def test_api_does_not_show_the_internal_cost(settings: Settings) -> None:
    schema = str(create_app(settings).openapi()).lower()
    assert "interviews_reserved" in schema
    for word in ("credit", "microdollar", "unpriced"):
        assert word not in schema, word


async def test_database_keeps_exactly_one_subscription(billing: Billing) -> None:
    alice = await billing.person("alice")
    await billing.organization(alice)
    changes = {
        "INSERT INTO subscriptions (workspace_id, status) SELECT workspace_id, 'inactive' FROM subscriptions": (
            "subscriptions_pkey"
        ),
        "DELETE FROM subscriptions": "fk_workspaces_subscription",
        "WITH added AS (INSERT INTO workspaces (id, kind, name, owner_user_id, retention_days)"
        " SELECT gen_random_uuid(), 'organization', 'New', owner_user_id, 90 FROM workspaces"
        " WHERE kind = 'organization' RETURNING id, owner_user_id)"
        " INSERT INTO workspace_members (workspace_id, user_id, role)"
        " SELECT id, owner_user_id, 'owner' FROM added": "fk_workspaces_subscription",
    }
    for statement, constraint in changes.items():
        with pytest.raises(IntegrityError, match=constraint):
            await billing.identity.query(statement)


async def test_only_the_platform_administrator_assigns_a_plan(billing: Billing) -> None:
    owner = await billing.person("alice")
    acme = await billing.organization(owner, seats=None)
    routes: list[tuple[str, str, dict[str, Any]]] = [
        ("PUT", f"/billing/admin/workspaces/{acme}/subscription", {"json": {"plan": "team_pilot"}}),
        ("GET", "/billing/admin/plan-requests", {}),
        ("POST", f"/billing/admin/plan-requests/{acme}/close", {"json": {}}),
    ]
    for method, path, options in routes:
        response = await owner.request(method, path, **options)
        assert (response.status_code, response.json()["detail"]) == (403, "Insufficient permissions"), path
    assert (await billing.entitlements(acme, owner))["plan"] is None

    response = await billing.assign(acme, "team", seats=7)
    assert response.status_code == 200, response.text
    assert response.json() == {
        "workspace_id": acme,
        "plan": "team",
        "status": "active",
        "period_start": response.json()["period_start"],
        "period_end": NEXT_YEAR.isoformat().replace("+00:00", "Z"),
        "seats": 7,
        "interviews_per_seat": 20,
    }
    found = await billing.entitlements(acme, owner)
    assert (found["plan"], found["interviews"]["limit"], found["interviews"]["is_monthly"]) == ("team", 140, True)
    [record] = [row for row in await billing.audit(acme) if row.action == "billing.plan_assigned"]
    assert (record.actor_user_id, record.target_id) == (billing.admin.user_id, UUID(acme))
    assert record.details == {
        "from": {"plan": None, "seats": None, "period_end": None},
        "to": {"plan": "team", "seats": 7, "period_end": NEXT_YEAR.isoformat()},
    }


async def test_plan_of_an_organization_does_not_touch_personal_workspaces(billing: Billing) -> None:
    owner = await billing.person("alice")
    acme, other = await billing.organization(owner, seats=None), await billing.organization(owner, "Other", seats=None)
    assert (await billing.assign(acme, "team", seats=3)).status_code == 200
    robin = await billing.join(acme, owner, "robin")
    for person in (owner, robin):
        assert (await billing.entitlements(await billing.personal(person), person))["plan"] == "trial"
        assert (await person.request("GET", "/user/me/")).json()["subscription_tier"] == "free"
        assert (await person.request("GET", "/billing/entitlements")).json()["tier"] == "free"
    assert (await billing.entitlements(other, owner))["plan"] is None

    assert (await billing.assign(await billing.personal(robin), "pro")).status_code == 200
    found = await billing.entitlements(acme, owner)
    assert (found["plan"], found["seats"]["total"]) == ("team", 3)


async def test_old_columns_repeat_the_plan(billing: Billing) -> None:
    """TEMP(step-5.12)"""
    owner = await billing.person("alice")
    acme = await billing.organization(owner, seats=None)
    await billing.assign(acme, "team_pilot")
    [listed] = (await owner.request("GET", "/orgs/mine")).json()
    assert listed["plan"] == "team"
    await billing.assign(await billing.personal(owner), "pro")
    # The other changes of the same rows keep the copy.
    await owner.request("PATCH", f"/workspaces/{acme}", json={"name": "Renamed"})
    await owner.request("PATCH", "/user/me/", json={"first_name": "Alice"})
    rows = await billing.identity.query(
        "SELECT o.name, o.plan, u.first_name, u.subscription_tier FROM organizations o"
        " JOIN users u ON u.id = o.owner_user_id"
    )
    assert rows == [("Renamed", "team", "Alice", "pro")]


async def test_seats_cannot_be_reduced_below_the_taken_ones(billing: Billing) -> None:
    owner = await billing.person("alice")
    acme = await billing.organization(owner, seats=None)
    await billing.assign(acme, "team", seats=10)
    await billing.join(acme, owner, "robin")
    await billing.invite(acme, owner, "guest@example.com")
    assert answer(await billing.assign(acme, "team", seats=2)) == (409, "SEATS_TAKEN")
    assert (await billing.entitlements(acme, owner))["seats"] == {"total": 10, "taken": 3}
    assert [row.action for row in await billing.audit(acme)].count("billing.plan_assigned") == 1
    for number in range(3):
        await billing.invite(acme, owner, f"more{number}@example.com")
    # Six seats are taken, and the pilot has five.
    assert answer(await billing.assign(acme, "team_pilot")) == (409, "SEATS_TAKEN")
    assert (await billing.assign(acme, "team", seats=6)).status_code == 200


async def test_pilot_lasts_thirty_days(billing: Billing) -> None:
    owner = await billing.person("alice")
    acme = await billing.organization(owner, seats=None)
    pilot = (await billing.assign(acme, "team_pilot")).json()
    lasts = datetime.fromisoformat(pilot["period_end"]) - datetime.fromisoformat(pilot["period_start"])
    assert (lasts, pilot["seats"]) == (timedelta(days=30), 5)
    # The same pilot again does not start a new period.
    assert (await billing.assign(acme, "team_pilot")).json() == pilot


async def test_wrong_assignments_are_refused(billing: Billing) -> None:
    owner = await billing.person("alice")
    acme, personal = await billing.organization(owner, seats=None), await billing.personal(owner)
    for workspace_id, plan in ((acme, "pro"), (personal, "team_pilot")):
        assert answer(await billing.assign(workspace_id, plan)) == (409, "PLAN_NOT_AVAILABLE")
    past = (datetime.now(UTC) - timedelta(days=1)).isoformat()
    wrong_terms: list[dict[str, Any]] = [{}, {"seats": 3, "period_end": past}, {"seats": 3, "period_end": None}]
    for terms in wrong_terms:
        assert answer(await billing.assign(acme, "team", **terms)) == (422, "PLAN_TERMS_INVALID")
    wrong_values: list[dict[str, Any]] = [{"seats": 0}, {"seats": 3, "period_end": "2030-01-01T00:00:00"}]
    for terms in wrong_values:
        assert answer(await billing.assign(acme, "team", **terms)) == (422, "VALIDATION_ERROR")
    # Nobody gets the trial again.
    assert answer(await billing.assign(personal, "trial")) == (422, "VALIDATION_ERROR")
    missing = "00000000-0000-4000-8000-000000000001"
    assert answer(await billing.assign(missing, "team", seats=3)) == (404, "WORKSPACE_NOT_FOUND")
    await owner.request("DELETE", f"/workspaces/{acme}")
    assert answer(await billing.assign(acme, "team", seats=3)) == (404, "WORKSPACE_NOT_FOUND")


async def test_owner_and_admins_see_the_plan_of_an_organization(billing: Billing) -> None:
    owner, stranger = await billing.person("alice"), await billing.person("stranger")
    acme = await billing.organization(owner)
    admin = await billing.join(acme, owner, "boris", "admin")
    member = await billing.join(acme, owner, "robin")
    assert await billing.entitlements(acme, admin) == await billing.entitlements(acme, owner)
    for session, status in ((member, 403), (stranger, 404), (billing.admin, 404)):
        response = await session.request("GET", f"/workspaces/{acme}/billing/entitlements")
        assert response.status_code == status


async def test_plan_stops_when_its_period_ends(billing: Billing) -> None:
    owner = await billing.person("alice")
    acme, personal = await billing.organization(owner), await billing.personal(owner)
    await billing.assign(personal, "pro")
    for workspace_id, plan in ((acme, "team"), (personal, "pro")):
        await billing.end_plan(workspace_id)
        found = await billing.entitlements(workspace_id, owner)
        assert (found["plan"], found["status"], found["interviews"]["limit"]) == (plan, "inactive", 0)
    old = (await owner.request("GET", "/billing/entitlements")).json()
    assert old == {"tier": "free", "limits": {"interviews_per_month": 0}, "usage": {"interviews_per_month": 0}}


async def test_old_entitlements_show_the_personal_workspace(billing: Billing) -> None:
    """TEMP(step-5.12): the frontend reads the tier and ``interviews_per_month``."""
    owner = await billing.person("alice")
    for tier, limit in (("free", 3), ("pro", 30)):
        response = await owner.request("GET", "/billing/entitlements")
        assert (response.status_code, response.json()) == (
            200,
            {"tier": tier, "limits": {"interviews_per_month": limit}, "usage": {"interviews_per_month": 0}},
        )
        await billing.assign(await billing.personal(owner), "pro")
    assert (await billing.identity.client.get("/api/v1/billing/entitlements")).status_code == 401


@pytest.mark.parametrize("tier", ["pro", "team"])
async def test_checkout_is_unavailable_and_keeps_the_plan(billing: Billing, tier: str) -> None:
    owner = await billing.person("alice")
    body = {"tier": tier, "success_url": "http://localhost/ok", "cancel_url": "http://localhost/cancel"}
    response = await owner.request("POST", "/billing/checkout-session", json=body)
    assert response.status_code == 503
    assert response.json() == {
        "code": "BILLING_UNAVAILABLE",
        "detail": "Billing is unavailable",
        "error_code": "BILLING_UNAVAILABLE",
    }
    assert (await billing.entitlements(await billing.personal(owner), owner))["plan"] == "trial"
