from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncEngine

from platform_core.config import Settings
from tests.integration_tests.identity.conftest import Identity, Session, running_identity


@dataclass
class Workspaces:
    """Shortcuts for people who share organizations. Every request goes through the HTTP API."""

    identity: Identity

    async def person(self, username: str, *, verified: bool = True, **profile: str) -> Session:
        session = await self.identity.sign_up(username, **profile)
        if verified:
            await self.identity.query("UPDATE users SET is_email_verified = true WHERE id = :id", id=session.user_id)
        return session

    async def organization(self, owner: Session, name: str = "Acme", seats: int | None = 100) -> str:
        """Without seats the organization stays without a plan, so nobody can be invited to it."""
        response = await owner.request("POST", "/workspaces", json={"name": name})
        assert response.status_code == 201, response.text
        workspace_id = str(response.json()["id"])
        if seats is not None:
            await self.set_seats(workspace_id, seats)
        return workspace_id

    async def set_seats(self, workspace_id: str, seats: int) -> None:
        await self.identity.query(
            "UPDATE subscriptions SET plan = 'team', status = 'active', period_start = now(), period_end = NULL,"
            " seats = :seats, interviews_per_seat = 20 WHERE workspace_id = :id",
            seats=seats,
            id=UUID(workspace_id),
        )

    async def invite(self, workspace_id: str, by: Session, email: str, role: str = "member") -> str:
        response = await by.request(
            "POST", f"/workspaces/{workspace_id}/invitations", json={"email": email, "role": role}
        )
        assert response.status_code == 201, response.text
        return str(response.json()["invitation_token"])

    async def join(self, workspace_id: str, owner: Session, username: str, role: str = "member") -> Session:
        session = await self.person(username)
        await self.enter(workspace_id, owner, session, role)
        return session

    async def enter(self, workspace_id: str, owner: Session, session: Session, role: str = "member") -> None:
        token = await self.invite(workspace_id, owner, f"{session.username}@example.com", role)
        response = await session.request("POST", f"/workspace-invitations/{token}/accept")
        assert response.status_code == 200, response.text

    async def members(self, workspace_id: str) -> dict[UUID, tuple[str, str]]:
        rows = await self.identity.query(
            "SELECT user_id, role, status FROM workspace_members WHERE workspace_id = :id", id=UUID(workspace_id)
        )
        return {row.user_id: (row.role, row.status) for row in rows}

    async def legacy_members(self, workspace_id: str) -> dict[UUID, tuple[str, str]]:
        rows = await self.identity.query(
            "SELECT user_id, role, status FROM organization_members WHERE organization_id = :id",
            id=UUID(workspace_id),
        )
        return {row.user_id: (row.role, row.status) for row in rows}

    async def audit(self, workspace_id: str) -> list[Any]:
        return await self.identity.query(
            "SELECT action, actor_user_id, target_id, details FROM audit_records WHERE workspace_id = :id ORDER BY id",
            id=UUID(workspace_id),
        )


@pytest_asyncio.fixture
async def workspaces(settings: Settings, engine: AsyncEngine) -> AsyncIterator[Workspaces]:
    async with running_identity(settings, engine) as identity:
        yield Workspaces(identity)
