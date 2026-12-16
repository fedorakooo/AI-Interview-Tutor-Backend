import asyncio
from collections import Counter
from collections.abc import Awaitable, Callable
from uuid import UUID

import pytest
from sqlalchemy import text

from platform_core.workspaces.entities import Workspace
from platform_core.workspaces.repository import WorkspaceRepository
from tests.integration_tests.billing.conftest import Billing, answer


def slow[**P, T](read: Callable[P, Awaitable[T]]) -> Callable[P, Awaitable[T]]:
    async def read_and_wait(*args: P.args, **options: P.kwargs) -> T:
        found = await read(*args, **options)
        await asyncio.sleep(0.05)
        return found

    return read_and_wait


@pytest.fixture
def slow_count(billing: Billing, monkeypatch: pytest.MonkeyPatch) -> None:
    """Every transaction waits between the count of the seats and its commit, so without the lock all would succeed."""
    monkeypatch.setattr(WorkspaceRepository, "count_seats", slow(WorkspaceRepository.count_seats))


def start_together(monkeypatch: pytest.MonkeyPatch, parties: int) -> None:
    """Every transaction waits with an open connection until the others also reach the lock of the workspace."""
    barrier, read = asyncio.Barrier(parties), WorkspaceRepository.get

    async def wait_and_read(
        self: WorkspaceRepository, workspace_id: UUID, *, for_update: bool = False
    ) -> Workspace | None:
        if for_update:
            await self._session.execute(text("SELECT 1"))
            await barrier.wait()
        return await read(self, workspace_id, for_update=for_update)

    monkeypatch.setattr(WorkspaceRepository, "get", wait_and_read)


@pytest.mark.parametrize("attempt", range(3))
async def test_one_of_ten_parallel_invitations_takes_the_last_seat(
    billing: Billing, slow_count: None, monkeypatch: pytest.MonkeyPatch, attempt: int
) -> None:
    owner = await billing.person("alice")
    acme = await billing.organization(owner, seats=2)
    start_together(monkeypatch, 10)
    responses = await asyncio.gather(*(billing.try_invite(acme, owner, f"guest{number}") for number in range(10)))
    assert Counter(response.status_code for response in responses) == {201: 1, 409: 9}
    assert {response.json()["code"] for response in responses if response.status_code == 409} == {"SEAT_LIMIT_REACHED"}
    assert len(await billing.identity.query("SELECT id FROM workspace_invitations")) == 1
    assert (await billing.entitlements(acme, owner))["seats"] == {"total": 2, "taken": 2}


@pytest.mark.parametrize("attempt", range(3))
async def test_seats_are_not_reduced_under_a_parallel_invitation(
    billing: Billing, slow_count: None, attempt: int
) -> None:
    owner = await billing.person("alice")
    acme = await billing.organization(owner, seats=2)
    invited, reduced = await asyncio.gather(
        billing.try_invite(acme, owner, "guest"), billing.assign(acme, "team", seats=1)
    )
    assert (invited.status_code, reduced.status_code) in {(201, 409), (409, 200)}
    seats = (await billing.entitlements(acme, owner))["seats"]
    assert seats["taken"] <= seats["total"]


async def test_owner_admins_members_and_invitations_take_seats(billing: Billing) -> None:
    owner = await billing.person("alice")
    acme = await billing.organization(owner, seats=4)
    admin = await billing.join(acme, owner, "boris", "admin")
    robin = await billing.join(acme, owner, "robin")
    await billing.invite(acme, owner, "guest@example.com")
    full = (409, "SEAT_LIMIT_REACHED")
    assert answer(await billing.try_invite(acme, admin, "late")) == full

    # A removal frees a seat.
    await owner.request("DELETE", f"/workspaces/{acme}/members/{robin.user_id}")
    assert (await billing.try_invite(acme, owner, "second")).status_code == 201
    assert answer(await billing.try_invite(acme, owner, "late")) == full
    # So does a revoked invitation.
    [first, _] = (await owner.request("GET", f"/workspaces/{acme}/invitations")).json()
    await owner.request("DELETE", f"/workspaces/{acme}/invitations/{first['id']}")
    assert (await billing.try_invite(acme, owner, "late")).status_code == 201


async def test_expired_invitation_frees_its_seat_without_any_job(billing: Billing) -> None:
    owner, robin = await billing.person("alice"), await billing.person("robin")
    acme = await billing.organization(owner, seats=2)
    token = await billing.invite(acme, owner, "robin@example.com")
    assert answer(await billing.try_invite(acme, owner, "guest")) == (409, "SEAT_LIMIT_REACHED")
    await billing.identity.query("UPDATE workspace_invitations SET expires_at = now()")
    # The row is still pending, because nothing has processed it.
    assert await billing.identity.query("SELECT status FROM workspace_invitations") == [("pending",)]
    assert (await billing.entitlements(acme, owner))["seats"]["taken"] == 1
    assert (await billing.try_invite(acme, owner, "guest")).status_code == 201
    assert answer(await robin.request("POST", f"/workspace-invitations/{token}/accept")) == (410, "INVITATION_EXPIRED")


async def test_organization_without_a_plan_in_force_cannot_invite(billing: Billing) -> None:
    owner, robin = await billing.person("alice"), await billing.person("robin")
    acme = await billing.organization(owner, seats=None)
    assert answer(await billing.try_invite(acme, owner, "robin")) == (409, "PLAN_REQUIRED")
    assert await billing.identity.query("SELECT id FROM workspace_invitations") == []

    await billing.set_seats(acme, 3)
    token = await billing.invite(acme, owner, "robin@example.com")
    await billing.end_plan(acme)
    assert answer(await billing.try_invite(acme, owner, "guest")) == (409, "PLAN_REQUIRED")
    # The invitation was sent while the plan was in force, and its seat is already taken.
    assert (await robin.request("POST", f"/workspace-invitations/{token}/accept")).status_code == 200


async def test_old_route_adds_members_without_a_plan_and_follows_a_plan(billing: Billing) -> None:
    """TEMP(step-5.12): the hiring flow works in organizations that never had a plan."""
    owner = await billing.person("alice")
    acme = await billing.organization(owner, seats=None)
    for name in ("boris", "clara", "denis"):
        await billing.person(name)

    async def add(name: str) -> tuple[int, str | None]:
        body = {"email": f"{name}@example.com", "role": "recruiter"}
        response = await owner.request("POST", f"/orgs/{acme}/members", json=body)
        return response.status_code, response.json().get("code")

    assert await add("boris") == (201, None)
    await billing.set_seats(acme, 2)
    assert await add("clara") == (409, "SEAT_LIMIT_REACHED")
    await billing.set_seats(acme, 4)
    # The pending invitation of the same person does not take a second seat.
    await billing.invite(acme, owner, "clara@example.com")
    await billing.invite(acme, owner, "guest@example.com")
    assert await add("clara") == (201, None)
    await billing.set_seats(acme, 10)
    await billing.end_plan(acme)
    assert await add("denis") == (409, "PLAN_REQUIRED")
    assert len(await billing.legacy_members(acme)) == 3
