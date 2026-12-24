"""The self-hosted installation counts the quizzes and never limits them."""

import asyncio

import pytest

from platform_core.config import Settings
from tests.integration_tests.quizzes.conftest import Quizzes, not_generated

MANY = 12


@pytest.fixture
def settings(settings: Settings) -> Settings:
    return settings.model_copy(update={"single_organization": True})


async def test_quizzes_are_counted_and_never_limited(quizzes: Quizzes) -> None:
    # Nobody has to verify an email, because there is no trial to protect.
    robin = await quizzes.reports.person("robin", verified=False)
    workspace_id = await quizzes.reports.personal(robin)

    responses = await asyncio.gather(*(quizzes.create(robin) for _ in range(MANY)))

    assert {item.status_code for item in responses} == {201}
    assert await quizzes.used(robin) == MANY
    options = (await robin.request("GET", f"/workspaces/{workspace_id}/quiz-options")).json()
    assert options["is_available"] is True
    await quizzes.deliver(not_generated(responses[0].json()["id"]))
    assert await quizzes.used(robin) == MANY - 1
    assert await quizzes.reports.counters(workspace_id) == (0, 0)


async def test_organization_needs_no_plan_for_quizzes(quizzes: Quizzes) -> None:
    owner = await quizzes.reports.person("alice")
    acme = await quizzes.reports.organization(owner, seats=None)
    await quizzes.reports.allow_self_training(acme, owner)

    for _ in range(MANY):
        await quizzes.created(owner, acme)

    found = (await owner.request("GET", f"/workspaces/{acme}/billing/entitlements")).json()
    assert (found["is_unlimited"], found["quizzes"]["used"]) == (True, MANY)
