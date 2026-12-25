from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from platform_core.billing.adapters.payment_lock import PaymentLock
from platform_core.billing.adapters.unit_of_work import BillingUnitOfWork
from platform_core.billing.application.background import CheckUsage, NotifyAboutPlanEnds
from platform_core.billing.application.entitlements import Entitlements, GetEntitlements
from platform_core.billing.application.interview_usage import InterviewUsage
from platform_core.billing.application.payments import PaymentTools
from platform_core.billing.application.plan_assignment import AssignPlan
from platform_core.billing.domain.plans import Plan, PlanLimits
from platform_core.billing.domain.reservation import Reservation
from platform_core.billing.domain.subscription import PlanTerms
from platform_core.config import Settings
from platform_core.notifications.plans import PlanEmails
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
        yield Billing(identity, await identity.sign_up("admin", role="PLATFORM_ADMIN"))


PLAN_PAGE = "http://localhost:3000/workspace-plan"


@dataclass
class Usage:
    """The operations of Billing with a clock that the test moves. Every call is a transaction of its own."""

    billing: Billing
    session_factory: async_sessionmaker[AsyncSession]
    limits: PlanLimits
    now: datetime = field(default_factory=lambda: datetime.now(UTC))

    def __post_init__(self) -> None:
        self.notifier = PlanEmails("test.send-email", PLAN_PAGE)
        self.interviews = InterviewUsage(BillingUnitOfWork.sharing, self.limits, self.notifier, self.clock)
        self.notify_about_plan_ends = NotifyAboutPlanEnds(self.unit_of_work, self.notifier, self.clock)
        self.check = CheckUsage(self.unit_of_work)

    def clock(self) -> datetime:
        return self.now

    def unit_of_work(self) -> BillingUnitOfWork:
        return BillingUnitOfWork(self.session_factory)

    async def assign(
        self, workspace_id: str, plan: Plan, seats: int | None = None, end: datetime | None = None
    ) -> None:
        if plan != Plan.TEAM_PILOT:
            end = end or self.now + timedelta(days=365)
        lock = PaymentLock(self.session_factory)
        assign_plan = AssignPlan(PaymentTools(self.unit_of_work, lock, None, {}, {}, self.limits, self.clock))
        admin_user_id = self.billing.admin.user_id
        await assign_plan(UUID(workspace_id), plan, PlanTerms(seats, end), actor_user_id=admin_user_id)

    async def entitlements(self, workspace_id: str, by: Session) -> Entitlements:
        return await GetEntitlements(self.unit_of_work, self.limits, self.clock)(UUID(workspace_id), by.user_id)

    async def counters(self, workspace_id: str, by: Session) -> tuple[int, int, int]:
        found = (await self.entitlements(workspace_id, by)).interviews
        return found.limit, found.used, found.reserved

    async def reserve(self, workspace_id: str, operation_id: UUID | None = None) -> Reservation:
        async with self.unit_of_work() as uow:
            return await self.interviews.reserve(
                UUID(workspace_id), operation_id or uuid4(), uow, expires_at=self.now + timedelta(minutes=30)
            )

    async def settle(self, operation_id: UUID, started_at: datetime | None = None) -> Reservation:
        async with self.unit_of_work() as uow:
            return await self.interviews.settle(operation_id, uow, started_at=started_at or self.now)

    async def release(self, operation_id: UUID) -> Reservation:
        async with self.unit_of_work() as uow:
            return await self.interviews.release(operation_id, uow)

    async def refund(self, operation_id: UUID) -> Reservation:
        async with self.unit_of_work() as uow:
            return await self.interviews.refund(operation_id, uow)

    async def use(self, workspace_id: str, count: int = 1) -> None:
        for _ in range(count):
            await self.settle((await self.reserve(workspace_id)).operation_id)

    async def periods(self, workspace_id: str) -> list[Any]:
        return await self.billing.identity.query(
            "SELECT plan, starts_at, ends_at, interview_limit, used, reserved FROM usage_periods"
            " WHERE workspace_id = :id ORDER BY starts_at",
            id=UUID(workspace_id),
        )

    async def ledger(self, workspace_id: str) -> list[Any]:
        return await self.billing.identity.query(
            "SELECT kind, interviews, amount_microdollars, unpriced, period_id, operation_id FROM credit_ledger"
            " WHERE workspace_id = :id ORDER BY id",
            id=UUID(workspace_id),
        )

    async def emails(self, template: str) -> list[tuple[str, str]]:
        """Return the address and the percent or the date of every stored email."""
        value = {"interview_pool_used": "percent", "plan_expiring": "expires_on"}[template]
        found = [item for item in await self.billing.identity.emails() if item["template"] == template]
        return sorted((item["to"], item["params"][value]) for item in found)


@pytest.fixture
def usage(billing: Billing, settings: Settings, session_factory: async_sessionmaker[AsyncSession]) -> Usage:
    return Usage(billing, session_factory, PlanLimits(**settings.billing.model_dump()))
