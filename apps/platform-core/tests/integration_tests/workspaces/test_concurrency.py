"""Parallel transactions on a real PostgreSQL.

Every transaction waits between its checks and its changes, so without the locks they would all act on an old state.
"""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any
from uuid import UUID

import httpx
import pytest
from sqlalchemy.exc import IntegrityError

from platform_core.workspaces.repository import InvitationRepository, WorkspaceRepository
from tests.integration_tests.workspaces.conftest import Workspaces

repeated = pytest.mark.parametrize("attempt", range(3))


def slow[**P, T](read: Callable[P, Awaitable[T]]) -> Callable[P, Awaitable[T]]:
    async def read_and_wait(*args: P.args, **options: P.kwargs) -> T:
        found = await read(*args, **options)
        await asyncio.sleep(0.05)
        return found

    return read_and_wait


@pytest.fixture
def slow_reads(workspaces: Workspaces, monkeypatch: pytest.MonkeyPatch) -> Callable[[], None]:
    """The preparation of a test stays fast, so the test calls this before the parallel requests."""

    def slow_down() -> None:
        reads: list[tuple[type[Any], str]] = [
            (WorkspaceRepository, "get_member"),
            (InvitationRepository, "get"),
            (InvitationRepository, "get_active"),
        ]
        for repository, name in reads:
            monkeypatch.setattr(repository, name, slow(getattr(repository, name)))

    return slow_down


async def statuses(*requests: Awaitable[httpx.Response]) -> tuple[int, ...]:
    return tuple(response.status_code for response in await asyncio.gather(*requests))


async def owners(workspaces: Workspaces, workspace_id: str) -> list[UUID]:
    return [user for user, (role, _) in (await workspaces.members(workspace_id)).items() if role == "owner"]


@repeated
async def test_parallel_transfer_removal_and_demotion_keep_one_owner(
    workspaces: Workspaces, slow_reads: Callable[[], None], attempt: int
) -> None:
    owner = await workspaces.person("alice")
    acme = await workspaces.organization(owner)
    first = await workspaces.join(acme, owner, "first", "admin")
    second = await workspaces.join(acme, owner, "second", "admin")
    url = f"/workspaces/{acme}"

    slow_reads()
    results = await statuses(
        owner.request("POST", f"{url}/transfer-ownership", json={"user_id": str(first.user_id)}),
        owner.request("POST", f"{url}/transfer-ownership", json={"user_id": str(second.user_id)}),
        owner.request("DELETE", f"{url}/members/{first.user_id}"),
        owner.request("PATCH", f"{url}/members/{second.user_id}", json={"role": "member"}),
        owner.request("DELETE", f"{url}/members/{owner.user_id}"),
        owner.request("PATCH", f"{url}/members/{owner.user_id}", json={"role": "member"}),
    )

    assert set(results) <= {200, 204, 403, 404, 409}
    assert results[:2].count(200) == 1
    [owner_user_id] = await owners(workspaces, acme)
    [row] = await workspaces.identity.query("SELECT owner_user_id FROM workspaces WHERE kind = 'organization'")
    assert row.owner_user_id == owner_user_id
    expected = {
        user: ("recruiter" if role == "member" else "admin", status)
        for user, (role, status) in (await workspaces.members(acme)).items()
    }
    assert await workspaces.legacy_members(acme) == expected


@repeated
async def test_parallel_acceptance_succeeds_once(
    workspaces: Workspaces, slow_reads: Callable[[], None], attempt: int
) -> None:
    owner, robin = await workspaces.person("alice"), await workspaces.person("robin")
    acme = await workspaces.organization(owner)
    token = await workspaces.invite(acme, owner, "robin@example.com")
    url = f"/workspace-invitations/{token}/accept"
    slow_reads()
    assert sorted(await statuses(*(robin.request("POST", url) for _ in range(5)))) == [200, 409, 409, 409, 409]
    actions = [row.action for row in await workspaces.audit(acme)]
    assert actions.count("workspace.member_joined") == 1


@repeated
async def test_invitation_is_either_accepted_or_revoked(
    workspaces: Workspaces, slow_reads: Callable[[], None], attempt: int
) -> None:
    owner, robin = await workspaces.person("alice"), await workspaces.person("robin")
    acme = await workspaces.organization(owner)
    token = await workspaces.invite(acme, owner, "robin@example.com")
    [invitation] = (await owner.request("GET", f"/workspaces/{acme}/invitations")).json()
    slow_reads()
    accepted, revoked = await statuses(
        robin.request("POST", f"/workspace-invitations/{token}/accept"),
        owner.request("DELETE", f"/workspaces/{acme}/invitations/{invitation['id']}"),
    )
    assert (accepted, revoked) in {(200, 409), (409, 204)}
    assert (robin.user_id in await workspaces.members(acme)) == (accepted == 200)


async def test_parallel_invitations_of_one_address_create_one(
    workspaces: Workspaces, slow_reads: Callable[[], None]
) -> None:
    owner = await workspaces.person("alice")
    acme = await workspaces.organization(owner)
    body = {"email": "robin@example.com"}
    slow_reads()
    results = await statuses(*(owner.request("POST", f"/workspaces/{acme}/invitations", json=body) for _ in range(5)))
    assert sorted(results) == [201, 409, 409, 409, 409]


@repeated
async def test_account_deletion_and_a_transfer_to_it_keep_one_owner(
    workspaces: Workspaces, slow_reads: Callable[[], None], attempt: int
) -> None:
    owner = await workspaces.person("alice")
    acme = await workspaces.organization(owner)
    robin = await workspaces.join(acme, owner, "robin")
    slow_reads()
    deleted, transferred = await statuses(
        robin.request("DELETE", "/user/me/"),
        owner.request("POST", f"/workspaces/{acme}/transfer-ownership", json={"user_id": str(robin.user_id)}),
    )
    assert (deleted, transferred) in {(204, 404), (409, 200)}
    assert await owners(workspaces, acme) == [robin.user_id if transferred == 200 else owner.user_id]


async def test_database_itself_keeps_one_owner(workspaces: Workspaces) -> None:
    """A mistake in the code cannot break the rule, because the constraints repeat it."""
    owner = await workspaces.person("alice")
    acme = await workspaces.organization(owner)
    await workspaces.join(acme, owner, "robin", "admin")
    changes = {
        "UPDATE workspace_members SET role = 'owner' WHERE role = 'admin'": "uq_workspace_members_owner",
        "UPDATE workspace_members SET role = 'admin' WHERE role = 'owner'": "fk_workspaces_owner_is_member",
        "DELETE FROM workspace_members WHERE role = 'owner'": "fk_workspaces_owner_is_member",
        "UPDATE workspace_members SET status = 'inactive', left_at = now() WHERE role = 'owner'": "owner_is_active",
        "UPDATE workspaces w SET owner_user_id = m.user_id FROM workspace_members m"
        " WHERE m.workspace_id = w.id AND m.role = 'admin'": "fk_workspaces_owner_is_member",
    }
    for statement, constraint in changes.items():
        with pytest.raises(IntegrityError, match=constraint):
            await workspaces.identity.query(statement)
