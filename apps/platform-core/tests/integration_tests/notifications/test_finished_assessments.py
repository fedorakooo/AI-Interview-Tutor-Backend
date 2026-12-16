from typing import Any
from uuid import UUID, uuid4

from shared_models.messaging.hiring_events import CandidateAssessmentCompleted, CandidateAssessmentCompletedPayload
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from platform_core.notifications.finished_assessments import NotifyAboutFinishedAssessment
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from tests.integration_tests.workspaces.conftest import Workspaces

PREFERENCES = "/user/me/notification-preferences"


async def finish(session_factory: async_sessionmaker[AsyncSession], workspace_id: str, repeats: int = 1) -> None:
    event = CandidateAssessmentCompleted(
        payload=CandidateAssessmentCompletedPayload(organization_id=UUID(workspace_id), attempt_id=uuid4())
    )
    for _ in range(repeats):
        async with SqlAlchemyUnitOfWork(session_factory) as uow:
            await NotifyAboutFinishedAssessment("test.send-email").handle(event, uow)


async def notifications(workspaces: Workspaces) -> list[dict[str, Any]]:
    emails = await workspaces.identity.emails()
    return sorted((item for item in emails if item["template"] == "assessment_completed"), key=lambda item: item["to"])


async def test_every_active_member_is_notified_once_unless_they_switched_it_off(
    workspaces: Workspaces, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    owner = await workspaces.person("alice")
    acme = await workspaces.organization(owner)
    robin, silent, former, blocked, unverified = [
        await workspaces.join(acme, owner, name) for name in ("robin", "silent", "former", "blocked", "unverified")
    ]
    await workspaces.person("stranger")
    await silent.request("PUT", PREFERENCES, json={"email_interview_complete": False})
    await robin.request("PUT", PREFERENCES, json={"email_marketing": False, "email_product": False})
    await owner.request("DELETE", f"/workspaces/{acme}/members/{former.user_id}")
    await workspaces.identity.query("UPDATE users SET is_blocked = true WHERE id = :id", id=blocked.user_id)
    await workspaces.identity.query("UPDATE users SET is_email_verified = false WHERE id = :id", id=unverified.user_id)

    await finish(session_factory, acme, repeats=2)

    emails = await notifications(workspaces)
    assert [item["to"] for item in emails] == ["alice@example.com", "robin@example.com"]
    assert len({item["message_id"] for item in emails}) == 2
    # Nothing about the candidate, not even an identifier.
    assert all(item["params"] == {"workspace_name": "Acme"} for item in emails)
    assert {item["category"] for item in emails} == {"notification"}


async def test_closed_or_unknown_organization_is_ignored(
    workspaces: Workspaces, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    owner = await workspaces.person("alice")
    acme = await workspaces.organization(owner)
    await owner.request("DELETE", f"/workspaces/{acme}")
    for workspace_id in (acme, str(uuid4())):
        await finish(session_factory, workspace_id)
    assert await notifications(workspaces) == []
