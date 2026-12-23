"""The sender that an extension gets. The plan emails use it too."""

from uuid import UUID, uuid4

from shared_models.messaging.send_email import EmailTemplate
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from platform_core.notifications.workspace_emails import WorkspaceEmails
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from tests.integration_tests.workspaces.conftest import Workspaces

TEMPLATE = EmailTemplate.ASSIGNMENT_FINISHED
PARAMS = {"assignment_title": "Python", "link": "http://localhost:3000/page"}
emails = WorkspaceEmails("test.send-email")


async def sent(workspaces: Workspaces) -> list[str]:
    found = [item for item in await workspaces.identity.emails() if item["template"] == TEMPLATE]
    assert all(item["params"] == {**PARAMS, "workspace_name": "Acme"} for item in found)
    return sorted(item["to"] for item in found)


async def test_repeated_email_is_sent_once_to_reachable_members(
    workspaces: Workspaces, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    owner = await workspaces.person("alice")
    acme = await workspaces.organization(owner)
    robin, blocked, unverified, gone = [
        await workspaces.join(acme, owner, name) for name in ("robin", "blocked", "unverified", "gone")
    ]
    await workspaces.identity.query("UPDATE users SET is_blocked = true WHERE id = :id", id=blocked.user_id)
    await workspaces.identity.query("UPDATE users SET is_email_verified = false WHERE id = :id", id=unverified.user_id)
    assert (await owner.request("DELETE", f"/workspaces/{acme}/members/{gone.user_id}")).status_code == 204
    outsider = await workspaces.person("outsider")
    people = [item.user_id for item in (robin, blocked, unverified, gone, outsider)] + [uuid4()]

    for _ in range(2):
        async with SqlAlchemyUnitOfWork(session_factory) as uow:
            await emails.send_to_members(UUID(acme), people, TEMPLATE, PARAMS, uow, key="one")
    assert await sent(workspaces) == ["robin@example.com"]
    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        await emails.send_to_members(UUID(acme), people, TEMPLATE, PARAMS, uow, key="two")
    assert await sent(workspaces) == ["robin@example.com"] * 2


async def test_managers_are_the_owner_and_the_admins_of_an_open_workspace(
    workspaces: Workspaces, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    owner = await workspaces.person("alice")
    acme = await workspaces.organization(owner)
    await workspaces.join(acme, owner, "boris", "admin")
    await workspaces.join(acme, owner, "robin")
    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        await emails.send_to_managers(UUID(acme), TEMPLATE, PARAMS, uow, key="one")
    managers = ["alice@example.com", "boris@example.com"]
    assert await sent(workspaces) == managers

    assert (await owner.request("DELETE", f"/workspaces/{acme}")).status_code == 204
    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        await emails.send_to_managers(UUID(acme), TEMPLATE, PARAMS, uow, key="two")
    assert await sent(workspaces) == managers
