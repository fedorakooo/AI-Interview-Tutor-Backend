import asyncio
from datetime import UTC, datetime, timedelta

from platform_core.billing.domain.plans import Plan
from tests.integration_tests.billing.conftest import PLAN_PAGE, Billing, Usage

# Far from the real time, because the tests also use organizations that start at the real time.
NOW = datetime(2035, 1, 31, 12, tzinfo=UTC)
WEEK = timedelta(days=7)


async def test_every_end_of_a_plan_is_announced_once(billing: Billing, usage: Usage) -> None:
    owner = await billing.person("alice")
    acme = await billing.organization(owner)
    await billing.join(acme, owner, "boris", "admin")
    await billing.join(acme, owner, "robin")
    usage.now, end = NOW, NOW + timedelta(days=60)
    await usage.assign(acme, Plan.TEAM, seats=3, end=end)
    usage.now = end - WEEK - timedelta(seconds=1)
    await usage.notify_about_plan_ends()
    assert await usage.emails("plan_expiring") == []

    usage.now = end - WEEK
    for _ in range(2):
        await asyncio.gather(*(usage.notify_about_plan_ends() for _ in range(3)))
    first = [("alice@example.com", "1 April 2035"), ("boris@example.com", "1 April 2035")]
    assert await usage.emails("plan_expiring") == first

    # A prolonged plan has another end.
    end += timedelta(days=30)
    await usage.assign(acme, Plan.TEAM, seats=3, end=end)
    await usage.notify_about_plan_ends()
    assert await usage.emails("plan_expiring") == first
    usage.now = end - timedelta(days=1)
    await usage.notify_about_plan_ends()
    assert await usage.emails("plan_expiring") == sorted(
        [*first, ("alice@example.com", "1 May 2035"), ("boris@example.com", "1 May 2035")]
    )


async def test_only_open_organizations_with_a_plan_in_force_are_told(billing: Billing, usage: Usage) -> None:
    owner = await billing.person("alice")
    pilot = await billing.organization(owner, "Pilot", seats=None)
    closed = await billing.organization(owner, "Closed", seats=None)
    usage.now = NOW
    for workspace_id in (pilot, closed):
        await usage.assign(workspace_id, Plan.TEAM_PILOT)
    await usage.assign(await billing.personal(owner), Plan.PRO, end=NOW + timedelta(days=33))
    assert (await owner.request("DELETE", f"/workspaces/{closed}")).status_code == 204
    # The pilot ends at this moment, so it is too late for a notice.
    usage.now = NOW + timedelta(days=30)
    await usage.notify_about_plan_ends()
    assert await usage.emails("plan_expiring") == []
    usage.now -= timedelta(days=1)
    await usage.notify_about_plan_ends()
    assert await usage.emails("plan_expiring") == [("alice@example.com", "2 March 2035")]


async def test_pool_emails_need_a_verified_address_of_an_active_account(billing: Billing, usage: Usage) -> None:
    owner = await billing.person("alice")
    acme = await billing.organization(owner)
    blocked, unverified = [await billing.join(acme, owner, name, "admin") for name in ("blocked", "unverified")]
    await billing.identity.query("UPDATE users SET is_blocked = true WHERE id = :id", id=blocked.user_id)
    await billing.identity.query("UPDATE users SET is_email_verified = false WHERE id = :id", id=unverified.user_id)
    usage.now = NOW
    await usage.assign(acme, Plan.TEAM_PILOT)
    await usage.use(acme, 8)
    [email] = [item for item in await billing.identity.emails() if item["template"] == "interview_pool_used"]
    assert email["to"] == "alice@example.com"
    assert email["params"] == {"percent": "80", "workspace_name": "Acme", "link": f"{PLAN_PAGE}?workspace_id={acme}"}
    await usage.use(acme, 2)
    assert await usage.emails("interview_pool_used") == [("alice@example.com", "100"), ("alice@example.com", "80")]


async def test_personal_workspace_gets_no_pool_email(billing: Billing, usage: Usage) -> None:
    alice = await billing.person("alice")
    await usage.use(await billing.personal(alice), 3)
    assert await usage.emails("interview_pool_used") == []


async def test_every_period_has_its_own_emails(billing: Billing, usage: Usage) -> None:
    owner = await billing.person("alice")
    acme = await billing.organization(owner, seats=None)
    usage.now = NOW
    await usage.assign(acme, Plan.TEAM, seats=1)
    for month in (1, 2):
        await usage.use(acme, 16)
        assert len(await usage.emails("interview_pool_used")) == month
        usage.now = NOW.replace(month=2, day=28)
