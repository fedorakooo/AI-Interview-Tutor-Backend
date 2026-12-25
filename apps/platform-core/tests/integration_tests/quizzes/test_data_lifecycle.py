"""The quizzes in the deletion of an account, of a workspace and of old data, and in the copy of the data."""

import asyncio
from typing import Any
from uuid import UUID

import httpx
import pytest

from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.quizzes.public import export_quizzes
from platform_core.workspaces.retention import ApplyRetention
from platform_core.workspaces.unit_of_work import WorkspacesUnitOfWork
from tests.integration_tests.identity.conftest import Session
from tests.integration_tests.quizzes.conftest import REFERENCE, SECRET, Quizzes, generated, not_generated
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


async def delete(quizzes: Quizzes, person: Session, quiz_id: str) -> httpx.Response:
    return await person.request("DELETE", f"/workspaces/{await quizzes.reports.personal(person)}/quizzes/{quiz_id}")


async def used_by_organization(quizzes: Quizzes, workspace_id: str) -> int:
    [row] = await quizzes.reports.query(
        "SELECT count(*) AS used FROM quiz_uses JOIN usage_periods period ON period.id = period_id"
        " WHERE workspace_id = :id AND NOT is_returned",
        id=UUID(workspace_id),
    )
    return int(row.used)


async def test_quiz_in_work_cannot_be_deleted_so_its_failure_returns_the_use(quizzes: Quizzes) -> None:
    robin = await quizzes.reports.person("robin")
    quiz_id = await quizzes.created(robin)

    assert answer(await delete(quizzes, robin, quiz_id)) == (409, "QUIZ_GENERATING")
    assert (await left(quizzes), await quizzes.used(robin)) == ({quiz_id}, 1)

    await quizzes.deliver(not_generated(quiz_id))
    assert await quizzes.used(robin) == 0
    assert (await delete(quizzes, robin, quiz_id)).status_code == 204
    await quizzes.deliver(not_generated(quiz_id), generated(quiz_id))
    assert (await left(quizzes), await quizzes.used(robin)) == (set(), 0)


@pytest.mark.parametrize(("result", "used"), [(generated, 1), (not_generated, 0)])
async def test_deletion_during_the_result_counts_only_a_delivered_quiz(
    quizzes: Quizzes, result: Any, used: int
) -> None:
    robin = await quizzes.reports.person("robin")
    quiz_id = await quizzes.created(robin)

    *deletions, _ = await asyncio.gather(
        *(delete(quizzes, robin, quiz_id) for _ in range(5)), quizzes.deliver(result(quiz_id))
    )

    assert {item.status_code for item in deletions} <= {204, 404, 409}
    assert await quizzes.used(robin) == used


@pytest.mark.parametrize("result", [generated, not_generated])
async def test_deleted_account_returns_the_use_of_a_quiz_in_work_once(quizzes: Quizzes, result: Any) -> None:
    owner, acme, robin = await prepare(quizzes)
    await quizzes.ready(robin, acme)
    waiting = await quizzes.created(robin, acme)
    assert await used_by_organization(quizzes, acme) == 2

    await quizzes.reports.delete_account(robin)
    await quizzes.deliver(result(waiting), result(waiting))

    assert await left(quizzes) == set()
    assert await used_by_organization(quizzes, acme) == 1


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
