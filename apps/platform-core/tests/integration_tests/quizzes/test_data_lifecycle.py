"""The quizzes in the deletion of an account, of a workspace and of old data, and in the copy of the data."""

from uuid import UUID

import pytest

from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.quizzes.public import export_quizzes
from platform_core.workspaces.retention import ApplyRetention
from platform_core.workspaces.unit_of_work import WorkspacesUnitOfWork
from tests.integration_tests.identity.conftest import Session
from tests.integration_tests.quizzes.conftest import REFERENCE, SECRET, Quizzes, generated
from tests.integration_tests.training.test_sessions import answer


async def prepare(quizzes: Quizzes) -> tuple[Session, str, Session]:
    """Return the owner of an organization, its id and a member."""
    owner = await quizzes.reports.person("alice")
    acme = await quizzes.reports.organization(owner)
    await quizzes.reports.allow_self_training(acme, owner)
    return owner, acme, await quizzes.reports.join(acme, owner, "robin")


async def left(quizzes: Quizzes) -> set[str]:
    return {row.id for row in await quizzes.reports.query("SELECT id::text FROM quizzes")}


def retention(quizzes: Quizzes) -> ApplyRetention:
    reports = quizzes.reports
    return ApplyRetention(
        lambda: WorkspacesUnitOfWork(reports.session_factory), [quizzes.module.retention_step], reports.clock
    )


async def test_person_deletes_a_quiz_of_the_personal_workspace(quizzes: Quizzes) -> None:
    owner, acme, robin = await prepare(quizzes)
    quiz, kept = await quizzes.ready(robin), await quizzes.created(robin, acme)
    await quizzes.answer(robin, quiz["questions"][3])
    personal = f"/workspaces/{await quizzes.reports.personal(robin)}/quizzes/{quiz['id']}"

    assert (await robin.request("DELETE", personal)).status_code == 204
    assert answer(await robin.request("DELETE", personal)) == (404, "QUIZ_NOT_FOUND")
    refused = await robin.request("DELETE", f"/workspaces/{acme}/quizzes/{kept}")
    assert answer(refused) == (403, "QUIZ_KEPT_BY_ORGANIZATION")

    assert await left(quizzes) == {kept}
    assert await quizzes.reports.query("SELECT 1 FROM quiz_attempts") == []
    # A deleted quiz gives no new one.
    assert await quizzes.used(robin) == 1
    assert answer(await quizzes.create(robin)) == (409, "QUIZ_LIMIT_EXCEEDED")
    # A result that comes late finds nothing.
    await quizzes.deliver(generated(quiz["id"]))


async def test_deleted_account_takes_its_quizzes_from_every_workspace(quizzes: Quizzes) -> None:
    owner, acme, robin = await prepare(quizzes)
    await quizzes.ready(robin)
    await quizzes.ready(robin, acme)
    kept = await quizzes.created(owner, acme)

    await quizzes.reports.delete_account(robin)

    assert await left(quizzes) == {kept}


async def test_organization_keeps_the_quizzes_until_its_term(quizzes: Quizzes) -> None:
    owner, acme, robin = await prepare(quizzes)
    old, personal = await quizzes.created(robin, acme), await quizzes.created(robin)
    quizzes.reports.wait(days=10)
    newer = await quizzes.created(robin, acme)

    quizzes.reports.wait(days=356)
    await retention(quizzes)()

    assert old not in await left(quizzes)
    assert await left(quizzes) == {newer, personal}


async def test_quizzes_of_a_former_member_wait_thirty_days(quizzes: Quizzes) -> None:
    owner, acme, robin = await prepare(quizzes)
    gone, kept = await quizzes.created(robin, acme), await quizzes.created(owner, acme)
    response = await owner.request("DELETE", f"/workspaces/{acme}/members/{robin.user_id}")
    assert response.status_code == 204, response.text

    quizzes.reports.wait(days=29)
    await retention(quizzes)()
    assert await left(quizzes) == {gone, kept}
    quizzes.reports.wait(days=2)
    await retention(quizzes)()
    assert await left(quizzes) == {kept}


async def test_erased_workspace_has_no_quizzes(quizzes: Quizzes) -> None:
    owner, acme, robin = await prepare(quizzes)
    await quizzes.ready(robin, acme)
    personal = await quizzes.created(robin)
    async with SqlAlchemyUnitOfWork(quizzes.reports.session_factory) as uow:
        await quizzes.module.retention_step.erase_workspace(UUID(acme), uow)
    assert await left(quizzes) == {personal}


@pytest.mark.parametrize("is_opened", [False, True])
async def test_copy_of_the_data_has_the_answers_but_no_hidden_solution(quizzes: Quizzes, is_opened: bool) -> None:
    robin = await quizzes.reports.person("robin")
    quiz = await quizzes.ready(robin)
    if is_opened:
        await quizzes.answer(robin, quiz["questions"][3], text="A lock")

    async with SqlAlchemyUnitOfWork(quizzes.reports.session_factory) as uow:
        workspace_id = UUID(await quizzes.reports.personal(robin))
        [exported] = await export_quizzes(workspace_id, robin.user_id, uow)

    assert (exported["topic"], len(exported["questions"])) == ("Python basics", 4)
    card = exported["questions"][3]
    assert [item["text"] for item in card["answers"]] == ["A lock"] * is_opened
    assert card["reference_answer"] == (REFERENCE if is_opened else None)
    assert SECRET not in str(exported["questions"][:3])
