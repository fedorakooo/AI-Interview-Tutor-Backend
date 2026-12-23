"""An account that nobody uses is deleted after 24 months. The clock of the test moves, and nobody waits."""

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from jwt_handler.handlers import JWTTokenHandler
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from platform_core.config import Settings
from platform_core.identity.emails import AccountEmails
from platform_core.identity.profile.deletion import DeleteAccount
from platform_core.identity.profile.inactivity import DeleteInactiveAccounts
from platform_core.identity.tokens import TokenService
from platform_core.identity.unit_of_work import IdentityUnitOfWork
from platform_core.workspaces.account_steps import DeletePersonalWorkspace, LeaveWorkspaces
from tests.integration_tests.identity.conftest import Session
from tests.integration_tests.workspaces.conftest import Workspaces

ACTIVITY = "SELECT last_active_at, inactivity_notice_at, modified_at FROM users WHERE id = :id"


@dataclass
class Inactivity:
    workspaces: Workspaces
    session_factory: async_sessionmaker[AsyncSession]
    emails: AccountEmails
    now: datetime = field(default_factory=lambda: datetime.now(UTC))

    def __post_init__(self) -> None:
        steps = [LeaveWorkspaces([]), DeletePersonalWorkspace()]
        delete_account = DeleteAccount(self.unit_of_work, steps, self.clock)
        self.run = DeleteInactiveAccounts(self.unit_of_work, delete_account, self.emails, self.clock)

    def clock(self) -> datetime:
        return self.now

    def unit_of_work(self) -> IdentityUnitOfWork:
        return IdentityUnitOfWork(self.session_factory)

    async def wait(self, days: int) -> None:
        """The task runs in between as rarely as the test needs it."""
        self.now += timedelta(days=days)
        await self.run()

    async def notices(self) -> list[tuple[str, str]]:
        """Return the address and the date of every notice."""
        found = [
            item for item in await self.workspaces.identity.emails() if item["template"] == "account_deletion_scheduled"
        ]
        return [(item["to"], item["params"]["deletes_on"]) for item in found]

    async def users(self) -> set[UUID]:
        return {row.id for row in await self.workspaces.identity.query("SELECT id FROM users")}


@pytest.fixture
def inactivity(
    workspaces: Workspaces,
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
) -> Inactivity:
    tokens = TokenService(JWTTokenHandler(settings.jwt.public_key, settings.jwt.private_key.get_secret_value()))
    return Inactivity(workspaces, session_factory, AccountEmails(tokens, settings.frontend, settings.rabbitmq))


def in_words(moment: datetime) -> str:
    return f"{moment.day} {moment:%B %Y}"


async def move_activity(workspaces: Workspaces, person: Session, days: int) -> None:
    await workspaces.identity.query(
        "UPDATE users SET last_active_at = last_active_at - make_interval(days => :days) WHERE id = :id",
        days=days,
        id=person.user_id,
    )


async def test_inactive_account_is_warned_and_deleted(inactivity: Inactivity, workspaces: Workspaces) -> None:
    robin = await workspaces.person("robin")
    [before] = await workspaces.identity.query(ACTIVITY, id=robin.user_id)

    await inactivity.wait(days=700)
    assert await inactivity.notices() == []
    await inactivity.wait(days=2)
    end = inactivity.now + timedelta(days=30)
    assert await inactivity.notices() == [("robin@example.com", in_words(end))]
    [after] = await workspaces.identity.query(ACTIVITY, id=robin.user_id)
    assert (after.last_active_at, after.inactivity_notice_at) == (before.last_active_at, inactivity.now)
    assert after.modified_at == before.modified_at

    await inactivity.wait(days=29)
    assert await inactivity.users() == {robin.user_id}
    await inactivity.wait(days=2)
    assert await inactivity.users() == set()
    assert len(await inactivity.notices()) == 1
    rows = await workspaces.identity.query("SELECT user_id, reason, status FROM account_deletions")
    assert [tuple(row) for row in rows] == [(robin.user_id, "inactive", "erasing")]


async def test_late_notice_still_leaves_30_days(inactivity: Inactivity, workspaces: Workspaces) -> None:
    """The task did not run for a long time, for example because Core was switched off."""
    robin = await workspaces.person("robin")
    await inactivity.wait(days=1000)
    assert await inactivity.notices() == [("robin@example.com", in_words(inactivity.now + timedelta(days=30)))]
    await inactivity.wait(days=29)
    assert await inactivity.users() == {robin.user_id}
    await inactivity.wait(days=1)
    assert await inactivity.users() == set()


@pytest.mark.parametrize("way", ["log_in", "refresh"])
async def test_sign_in_after_the_notice_cancels_the_deletion(
    inactivity: Inactivity, workspaces: Workspaces, way: str
) -> None:
    robin = await workspaces.person("robin")
    await move_activity(workspaces, robin, days=710)
    await inactivity.run()
    assert len(await inactivity.notices()) == 1

    if way == "log_in":
        await robin.log_in()
    else:
        assert (await robin.refresh()).status_code == 200

    [row] = await workspaces.identity.query(ACTIVITY, id=robin.user_id)
    assert row.inactivity_notice_at is None
    assert inactivity.now - row.last_active_at < timedelta(minutes=5)
    await inactivity.wait(days=31)
    assert await inactivity.users() == {robin.user_id}
    assert len(await inactivity.notices()) == 1
    # The next absence starts from the beginning.
    await inactivity.wait(days=672)
    assert len(await inactivity.notices()) == 2


async def test_owner_of_an_organization_is_not_deleted(inactivity: Inactivity, workspaces: Workspaces) -> None:
    owner, second = await workspaces.person("alice"), await workspaces.person("boris")
    acme = await workspaces.organization(owner)
    closed = await workspaces.organization(second)
    assert (await second.request("DELETE", f"/workspaces/{closed}")).status_code == 204
    robin = await workspaces.join(acme, owner, "robin")

    await inactivity.wait(days=1000)
    await inactivity.wait(days=100)

    assert [to for to, _ in await inactivity.notices()] == [f"{robin.username}@example.com"]
    assert await inactivity.users() == {owner.user_id, second.user_id}


async def test_blocked_account_waits_for_the_platform_team(inactivity: Inactivity, workspaces: Workspaces) -> None:
    robin = await workspaces.person("robin")
    await workspaces.identity.query("UPDATE users SET is_blocked = true")
    await inactivity.wait(days=1000)
    await inactivity.wait(days=100)
    assert await inactivity.notices() == []
    assert await inactivity.users() == {robin.user_id}


async def test_activity_is_stored_at_most_once_a_day(workspaces: Workspaces) -> None:
    robin = await workspaces.person("robin")
    [first] = await workspaces.identity.query(ACTIVITY, id=robin.user_id)
    await robin.log_in()
    assert (await robin.refresh()).status_code == 200
    [second] = await workspaces.identity.query(ACTIVITY, id=robin.user_id)
    assert second == first

    await move_activity(workspaces, robin, days=2)
    # A request alone writes nothing.
    assert (await robin.request("GET", "/user/me/")).status_code == 200
    [idle] = await workspaces.identity.query(ACTIVITY, id=robin.user_id)
    assert idle.last_active_at < first.last_active_at
    await robin.log_in()
    [third] = await workspaces.identity.query(ACTIVITY, id=robin.user_id)
    assert third.last_active_at > first.last_active_at
