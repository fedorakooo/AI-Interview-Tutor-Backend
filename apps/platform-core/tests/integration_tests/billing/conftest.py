from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import httpx
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncEngine

from platform_core.config import Settings
from tests.integration_tests.identity.conftest import Session, running_identity
from tests.integration_tests.workspaces.conftest import Workspaces

NEXT_YEAR = (datetime.now(UTC) + timedelta(days=365)).replace(microsecond=0)


@dataclass
class Billing(Workspaces):
    """People, their organizations and the administrator of the platform."""

    admin: Session

    async def assign(self, workspace_id: str, plan: str, **terms: Any) -> httpx.Response:
        if plan != "team_pilot":
            terms.setdefault("period_end", NEXT_YEAR.isoformat())
        path = f"/billing/admin/workspaces/{workspace_id}/subscription"
        return await self.admin.request("PUT", path, json={"plan": plan, **terms})

    async def try_invite(self, workspace_id: str, by: Session, name: str) -> httpx.Response:
        body = {"email": f"{name}@example.com"}
        return await by.request("POST", f"/workspaces/{workspace_id}/invitations", json=body)

    async def request_plan(self, workspace_id: str, by: Session, plan: str) -> httpx.Response:
        return await by.request("POST", f"/workspaces/{workspace_id}/plan-requests", json={"plan": plan})

    async def entitlements(self, workspace_id: str, by: Session) -> dict[str, Any]:
        response = await by.request("GET", f"/workspaces/{workspace_id}/billing/entitlements")
        assert response.status_code == 200, response.text
        found: dict[str, Any] = response.json()
        return found

    async def personal(self, session: Session) -> str:
        [row] = await self.identity.query(
            "SELECT id FROM workspaces WHERE owner_user_id = :id AND kind = 'personal'", id=session.user_id
        )
        return str(row.id)

    async def end_plan(self, workspace_id: str) -> None:
        await self.identity.query(
            "UPDATE subscriptions SET period_start = now() - interval '2 days', period_end = now() - interval '1 day'"
            " WHERE workspace_id = :id",
            id=UUID(workspace_id),
        )


def answer(response: httpx.Response) -> tuple[int, str]:
    return response.status_code, response.json()["code"]


@pytest_asyncio.fixture
async def billing(settings: Settings, engine: AsyncEngine) -> AsyncIterator[Billing]:
    async with running_identity(settings, engine) as identity:
        yield Billing(identity, await identity.sign_up("admin", role="ADMIN"))
