"""The self-hosted installation: one organization, and the usage is counted but never limited."""

import asyncio
from collections import Counter
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from platform_core.billing.module import BillingModule, build_billing
from platform_core.billing.public import IInterviewUsage, QuizLimitExceededError, UsageLimitExceededError
from platform_core.config import Settings
from platform_core.notifications.plans import PlanEmails
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.workspaces.repository import WorkspaceRepository
from tests.integration_tests.identity.conftest import Session, running_identity
from tests.integration_tests.workspaces.conftest import Workspaces
from tests.integration_tests.workspaces.test_concurrency import slow

MANY = 25


@pytest_asyncio.fixture
async def installation(settings: Settings, engine: AsyncEngine) -> AsyncIterator[Workspaces]:
    async with running_identity(settings.model_copy(update={"single_organization": True}), engine) as identity:
        yield Workspaces(identity)


def billing_of(
    settings: Settings, session_factory: async_sessionmaker[AsyncSession], *, is_single: bool
) -> BillingModule:
    notifier = PlanEmails("test.send-email", "http://localhost:3000/workspace-plan")
    return build_billing(settings.model_copy(update={"single_organization": is_single}), session_factory, notifier)


@pytest.fixture
def usage(settings: Settings, session_factory: async_sessionmaker[AsyncSession]) -> IInterviewUsage:
    return billing_of(settings, session_factory, is_single=True).interview_usage


async def use(
    usage: IInterviewUsage, session_factory: async_sessionmaker[AsyncSession], workspace_id: str, count: int
) -> None:
    now = datetime.now(UTC)
    for _ in range(count):
        operation_id = uuid4()
        async with SqlAlchemyUnitOfWork(session_factory) as uow:
            await usage.reserve(UUID(workspace_id), operation_id, uow, expires_at=now + timedelta(minutes=30))
        async with SqlAlchemyUnitOfWork(session_factory) as uow:
            await usage.settle(operation_id, uow, started_at=now)


async def entitlements(session: Session, workspace_id: str) -> dict[str, object]:
    response = await session.request("GET", f"/workspaces/{workspace_id}/billing/entitlements")
    assert response.status_code == 200, response.text
    return dict(response.json())


async def test_second_organization_is_refused(installation: Workspaces) -> None:
    alice, bella = await installation.person("alice"), await installation.person("bella")
    acme = await installation.organization(alice, seats=None)
    for person in (alice, bella):
        response = await person.request("POST", "/workspaces", json={"name": "Second"})
        assert (response.status_code, response.json()["code"]) == (409, "ORGANIZATION_EXISTS")
    # A closed organization cannot be opened again, so it must not leave the company without one.
    assert (await alice.request("DELETE", f"/workspaces/{acme}")).status_code == 204
    assert (await bella.request("POST", "/workspaces", json={"name": "Next"})).status_code == 201


@pytest.mark.parametrize("attempt", range(3))
async def test_one_of_parallel_requests_creates_the_organization(
    installation: Workspaces, monkeypatch: pytest.MonkeyPatch, attempt: int
) -> None:
    people = [await installation.person(f"person{letter}") for letter in "abcdefgh"]
    monkeypatch.setattr(WorkspaceRepository, "has_open_organization", slow(WorkspaceRepository.has_open_organization))
    responses = await asyncio.gather(
        *(person.request("POST", "/workspaces", json={"name": "Acme"}) for person in people)
    )
    assert Counter(response.status_code for response in responses) == {201: 1, 409: 7}
    [row] = await installation.identity.query("SELECT count(*) FROM workspaces WHERE kind = 'organization'")
    assert row[0] == 1


async def test_hosted_edition_keeps_several_organizations(workspaces: Workspaces) -> None:
    alice = await workspaces.person("alice")
    assert await workspaces.organization(alice, "First") != await workspaces.organization(alice, "Second")


async def test_usage_is_counted_and_never_limited(
    installation: Workspaces, usage: IInterviewUsage, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    # Nobody has to verify an email, because there is no trial to protect.
    alice = await installation.person("alice", verified=False)
    acme = await installation.organization(alice, seats=None)
    [personal, _] = (await alice.request("GET", "/workspaces")).json()
    for workspace_id in (personal["id"], acme):
        await use(usage, session_factory, workspace_id, MANY)
        found = await entitlements(alice, workspace_id)
        assert (found["is_unlimited"], found["status"], found["period_end"]) == (True, "active", None)
        assert found["usage"] == {"interviews_used": MANY, "interviews_reserved": 0}
        [ledger] = await installation.identity.query(
            "SELECT sum(interviews) FROM credit_ledger WHERE workspace_id = :id", id=UUID(workspace_id)
        )
        assert ledger[0] == MANY
    assert await installation.identity.emails() == [
        item for item in await installation.identity.emails() if item["template"] == "email_verification"
    ]


async def test_members_need_no_plan(installation: Workspaces) -> None:
    alice = await installation.person("alice")
    acme = await installation.organization(alice, seats=None)
    for name in ("bella", "clara", "diana"):
        await installation.join(acme, alice, name)
    assert (await entitlements(alice, acme))["seats"]["taken"] == 4  # type: ignore[index]


async def test_stored_limits_and_packs_are_left_alone(
    installation: Workspaces, usage: IInterviewUsage, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """A database of the hosted edition can hold a small plan and a pack. Neither one refuses or pays for anything."""
    alice = await installation.person("alice")
    acme = await installation.organization(alice, seats=1)
    await installation.identity.query(
        "INSERT INTO interview_packs (id, workspace_id, payment_id, interviews, purchased_at, expires_at)"
        " VALUES (gen_random_uuid(), :id, 'pi_1', 10, now(), now() + interval '1 year')",
        id=UUID(acme),
    )
    await installation.join(acme, alice, "bella")
    await use(usage, session_factory, acme, MANY)
    found = await entitlements(alice, acme)
    assert found["usage"] == {"interviews_used": MANY, "interviews_reserved": 0}
    [pack] = await installation.identity.query("SELECT used, reserved FROM interview_packs")
    assert tuple(pack) == (0, 0)


async def test_hosted_edition_enforces_the_limits(
    workspaces: Workspaces, settings: Settings, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """The same actions that the tests of the installation repeat without an end."""
    alice = await workspaces.person("alice")
    [personal] = (await alice.request("GET", "/workspaces")).json()
    hosted = billing_of(settings, session_factory, is_single=False)
    await use(hosted.interview_usage, session_factory, personal["id"], settings.billing.trial_interviews)
    with pytest.raises(UsageLimitExceededError):
        await use(hosted.interview_usage, session_factory, personal["id"], 1)
    for _ in range(settings.billing.trial_quizzes):
        async with SqlAlchemyUnitOfWork(session_factory) as uow:
            await hosted.quiz_usage.use(UUID(personal["id"]), uuid4(), uow)
    with pytest.raises(QuizLimitExceededError):
        async with SqlAlchemyUnitOfWork(session_factory) as uow:
            await hosted.quiz_usage.use(UUID(personal["id"]), uuid4(), uow)
    acme = await workspaces.organization(alice, seats=1)
    refused = await alice.request(
        "POST", f"/workspaces/{acme}/invitations", json={"email": "bella@example.com", "role": "member"}
    )
    assert (refused.status_code, refused.json()["code"]) == (409, "SEAT_LIMIT_REACHED")


async def test_plans_cannot_be_requested_or_given(installation: Workspaces) -> None:
    admin = await installation.identity.sign_up("admin", role="PLATFORM_ADMIN")
    [personal] = (await admin.request("GET", "/workspaces")).json()
    requested = await admin.request("POST", f"/workspaces/{personal['id']}/plan-requests", json={"plan": "pro"})
    assert requested.status_code == 404
    assert (await admin.request("GET", "/billing/admin/plan-requests")).status_code == 404


async def test_stored_plan_returns_with_the_limits(
    settings: Settings, engine: AsyncEngine, usage: IInterviewUsage, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """The mode is only configuration: it changes nothing in the subscriptions."""
    async with running_identity(settings, engine) as identity:
        hosted = Workspaces(identity)
        alice = await hosted.person("alice")
        [personal] = (await alice.request("GET", "/workspaces")).json()
        await use(usage, session_factory, personal["id"], 5)
        found = await entitlements(alice, personal["id"])
        assert (found["plan"], found["is_unlimited"]) == ("trial", False)
        assert found["interviews"]["limit"] == 3  # type: ignore[index]
        assert found["usage"] == {"interviews_used": 0, "interviews_reserved": 0}
