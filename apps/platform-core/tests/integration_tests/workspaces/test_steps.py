"""The seam that Billing uses: a step sees the change, shares its transaction and can refuse it."""

from collections.abc import AsyncIterator
from uuid import UUID

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncEngine

from platform_core import container
from platform_core.config import Settings
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.workspaces.module import build_workspaces
from platform_core.workspaces.public import Invitation, IWorkspaceStep, Workspace, count_seats
from tests.integration_tests.identity.conftest import profile, running_identity
from tests.integration_tests.workspaces.conftest import Workspaces


class NoSeatsError(Exception):
    pass


class Seats(IWorkspaceStep):
    limit = 100

    def __init__(self) -> None:
        self.events: list[tuple[str, int]] = []

    async def workspace_created(self, workspace: Workspace, uow: SqlAlchemyUnitOfWork) -> None:
        await self._check(f"{workspace.kind} created", workspace.id, uow)

    async def invitation_created(self, invitation: Invitation, uow: SqlAlchemyUnitOfWork) -> None:
        await self._check("invited", invitation.workspace_id, uow)

    async def workspace_closed(self, workspace_id: UUID, user_id: UUID, uow: SqlAlchemyUnitOfWork) -> None:
        await self._check("closed", workspace_id, uow)

    async def member_joined(self, workspace_id: UUID, user_id: UUID, uow: SqlAlchemyUnitOfWork) -> None:
        await self._check("joined", workspace_id, uow)

    async def member_added(self, workspace_id: UUID, user_id: UUID, uow: SqlAlchemyUnitOfWork) -> None:
        await self._check("added", workspace_id, uow)

    async def member_left(self, workspace_id: UUID, user_id: UUID, uow: SqlAlchemyUnitOfWork) -> None:
        await self._check("left", workspace_id, uow)

    async def _check(self, event: str, workspace_id: UUID, uow: SqlAlchemyUnitOfWork) -> None:
        taken = await count_seats(workspace_id, uow)
        self.events.append((event, taken))
        if taken > self.limit:
            raise NoSeatsError()


@pytest.fixture
def seats() -> Seats:
    return Seats()


@pytest_asyncio.fixture
async def with_seats(
    settings: Settings, engine: AsyncEngine, seats: Seats, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[Workspaces]:
    monkeypatch.setattr(
        container,
        "build_workspaces",
        lambda sessions, sender, steps: build_workspaces(sessions, sender, [*steps, seats]),
    )
    async with running_identity(settings, engine, raise_app_exceptions=False) as identity:
        yield Workspaces(identity)


async def test_steps_follow_the_seats(with_seats: Workspaces, seats: Seats) -> None:
    owner = await with_seats.person("alice")
    acme = await with_seats.organization(owner)
    robin = await with_seats.join(acme, owner, "robin")
    await owner.request("DELETE", f"/workspaces/{acme}/members/{robin.user_id}")
    await owner.request("POST", f"/orgs/{acme}/members", json={"email": "robin@example.com"})
    await owner.request("DELETE", f"/workspaces/{acme}")
    assert seats.events == [
        ("personal created", 1),
        ("organization created", 1),
        ("personal created", 1),
        ("invited", 2),
        ("joined", 2),
        ("left", 1),
        ("joined", 2),
        ("added", 2),
        ("closed", 2),
    ]


async def test_late_invitation_gives_its_seat_back(with_seats: Workspaces, seats: Seats) -> None:
    owner = await with_seats.person("alice")
    acme = await with_seats.organization(owner)
    await with_seats.invite(acme, owner, "first@example.com")
    await with_seats.identity.query("UPDATE workspace_invitations SET expires_at = now()")
    await with_seats.invite(acme, owner, "second@example.com")
    assert seats.events[-2:] == [("invited", 2), ("invited", 2)]


async def test_refused_change_leaves_no_trace(with_seats: Workspaces, seats: Seats) -> None:
    owner = await with_seats.person("alice")
    acme = await with_seats.organization(owner)
    seats.limit = 1
    response = await owner.request("POST", f"/workspaces/{acme}/invitations", json={"email": "robin@example.com"})
    assert response.status_code == 500
    assert await with_seats.identity.query("SELECT id FROM workspace_invitations") == []
    assert [row.action for row in await with_seats.audit(acme)] == ["workspace.created"]

    seats.limit = 0
    assert (await owner.request("POST", "/workspaces", json={"name": "Second"})).status_code == 500
    assert (await with_seats.identity.client.post("/api/v1/auth/signup", json=profile("robin"))).status_code == 500
    assert len(await with_seats.identity.query("SELECT id FROM users")) == 1
    assert len(await with_seats.identity.query("SELECT id FROM organizations")) == 1
