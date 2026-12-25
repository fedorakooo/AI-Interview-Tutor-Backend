import asyncio
import json
from typing import Any
from uuid import UUID, uuid4

import pytest
from contracts.interview import InterviewLevel
from contracts.messaging.quiz_events import GeneratedQuestion, QuizInput

from tests.integration_tests.assessment.conftest import ADEQUATE, WEAK
from tests.integration_tests.identity.conftest import Session
from tests.integration_tests.quizzes.conftest import QUESTIONS, SECRET, Quizzes, generated, not_generated
from tests.integration_tests.training.test_sessions import answer

LIMIT = (409, "QUIZ_LIMIT_EXCEEDED")
BROKEN = [*QUESTIONS[:3], GeneratedQuestion(type="flashcard", prompt=f"{SECRET} card")]


async def test_quiz_is_written_by_the_worker_and_shows_no_answers(quizzes: Quizzes) -> None:
    robin = await quizzes.reports.person("robin")

    response = await quizzes.create(robin)

    created = response.json()
    assert (response.status_code, created["status"], created["questions"]) == (201, "generating", [])
    assert created["topic"] == {"title": "Python basics", "session_id": None, "topic_id": None, "template_id": None}
    [task] = await quizzes.tasks("quiz-requested")
    assert created["id"] in str(task.body)
    path = f"quizzes/{created['id']}/generation-input"
    asked = QuizInput.model_validate_json((await quizzes.worker_input(path)).content)
    assert (asked.topic, asked.level, asked.question_count) == ("Python basics", InterviewLevel.MIDDLE, 4)
    assert (await quizzes.worker_input(path, token=None)).status_code == 401

    await quizzes.deliver(generated(created["id"]))

    quiz = await quizzes.get(robin, created["id"])
    assert (quiz["status"], len(quiz["questions"]), quiz["recheck"]) == ("ready", 4, None)
    assert quiz["result"] == {"total": 4, "answered": 0, "correct": 0, "is_finished": False}
    assert all(item["solution"] is None and item["can_answer"] for item in quiz["questions"])
    # Neither the solutions nor a sign of the right choice: a choice has only its id and its text.
    assert SECRET not in json.dumps(quiz) and "correct_choice" not in json.dumps(quiz)
    assert {key for item in quiz["questions"] for choice in item["choices"] for key in choice} == {"id", "text"}
    # Nobody waits for the questions any more.
    assert (await quizzes.worker_input(path)).status_code == 404


async def test_parallel_requests_at_the_last_quiz_create_one(quizzes: Quizzes) -> None:
    robin = await quizzes.reports.person("robin")

    responses = await asyncio.gather(*(quizzes.create(robin) for _ in range(20)))

    assert sorted(item.status_code for item in responses) == [201] + [409] * 19
    assert {answer(item) for item in responses if item.status_code == 409} == {LIMIT}
    assert len(await quizzes.reports.query("SELECT 1 FROM quizzes")) == 1
    assert len(await quizzes.tasks("quiz-requested")) == 1
    assert await quizzes.used(robin) == 1
    # A quiz takes no interview.
    assert await quizzes.reports.counters(await quizzes.reports.personal(robin)) == (0, 0)


async def test_members_of_one_organization_share_the_limit(quizzes: Quizzes) -> None:
    owner = await quizzes.reports.person("alice")
    acme = await quizzes.reports.organization(owner, seats=2)
    await quizzes.reports.allow_self_training(acme, owner)
    robin = await quizzes.reports.join(acme, owner, "robin")
    for _ in range(9):
        await quizzes.created(owner, acme)

    responses = await asyncio.gather(*(quizzes.create(person, acme) for person in [owner, robin] * 10))

    assert sorted(item.status_code for item in responses) == [201] + [409] * 19


async def test_parallel_repeats_with_one_key_create_one_quiz(quizzes: Quizzes) -> None:
    robin = await quizzes.reports.person("robin")

    responses = await asyncio.gather(*(quizzes.create(robin, key="same") for _ in range(10)))

    assert sorted(item.status_code for item in responses) == [200] * 9 + [201]
    assert len({item.json()["id"] for item in responses}) == 1
    assert await quizzes.used(robin) == 1
    other = await quizzes.create(robin, key="same", level="senior")
    assert answer(other) == (409, "IDEMPOTENCY_KEY_REUSED")


@pytest.mark.parametrize("questions", [BROKEN, QUESTIONS[:3]])
async def test_malformed_quiz_is_hidden_and_returns_its_use(
    quizzes: Quizzes, questions: list[GeneratedQuestion], caplog: pytest.LogCaptureFixture
) -> None:
    robin = await quizzes.reports.person("robin")
    quiz_id = await quizzes.created(robin)
    assert await quizzes.used(robin) == 1

    # The second delivery and a later good quiz change nothing.
    await quizzes.deliver(generated(quiz_id, questions), generated(quiz_id, questions), generated(quiz_id))

    quiz = await quizzes.get(robin, quiz_id)
    assert (quiz["status"], quiz["failure"], quiz["questions"]) == ("failed", "malformed", [])
    assert await quizzes.reports.query("SELECT 1 FROM quiz_questions") == []
    assert await quizzes.used(robin) == 0
    assert "Quiz is refused" in caplog.text and SECRET not in caplog.text
    await quizzes.created(robin)
    assert answer(await quizzes.create(robin)) == LIMIT


async def test_failure_of_the_worker_returns_the_use_once(quizzes: Quizzes) -> None:
    robin = await quizzes.reports.person("robin")
    quiz_id = await quizzes.created(robin)

    await quizzes.deliver(not_generated(quiz_id), not_generated(quiz_id))

    quiz = await quizzes.get(robin, quiz_id)
    assert (quiz["status"], quiz["failure"], await quizzes.used(robin)) == ("failed", "unavailable", 0)
    # A ready quiz cannot fail any more.
    ready = await quizzes.ready(robin)
    await quizzes.deliver(not_generated(ready["id"]))
    assert ((await quizzes.get(robin, ready["id"]))["status"], await quizzes.used(robin)) == ("ready", 1)


async def test_lost_task_is_repeated_once_and_then_fails(quizzes: Quizzes) -> None:
    robin = await quizzes.reports.person("robin")
    quiz_id = await quizzes.created(robin)
    assert not await quizzes.finish_overdue()

    quizzes.reports.wait(minutes=15)
    assert await quizzes.finish_overdue()
    assert not await quizzes.finish_overdue()
    assert len(await quizzes.tasks("quiz-requested")) == 2
    assert (await quizzes.get(robin, quiz_id))["status"] == "generating"

    quizzes.reports.wait(minutes=15)
    assert await quizzes.finish_overdue()
    assert ((await quizzes.get(robin, quiz_id))["failure"], await quizzes.used(robin)) == ("unavailable", 0)


async def test_weak_topics_are_offered_and_their_titles_come_from_the_reports(quizzes: Quizzes) -> None:
    reports = quizzes.reports
    robin = await reports.person("robin")
    personal = await reports.personal(robin)
    options = f"/workspaces/{personal}/quiz-options"
    assert (await robin.request("GET", options)).json() == {"is_available": True, "weak_topics": []}
    first = await reports.interview(robin)
    [weak, strong, *_] = (await reports.get_context(first)).template.topics
    levels = {weak.id: WEAK, strong.id: ADEQUATE}
    await reports.score(first, levels=levels)
    await reports.deliver_end(first)

    found = (await robin.request("GET", options)).json()

    [topic] = found["weak_topics"]
    assert (topic["topic_id"], topic["title"], topic["session_id"]) == (weak.id, weak.skill, first)
    assert (topic["is_recurring"], topic["level"]) == (False, "junior")
    chosen = {"session_id": topic["session_id"], "topic_id": topic["topic_id"]}
    created = (await quizzes.create(robin, topic=chosen)).json()
    assert created["topic"] == {**chosen, "title": weak.skill, "template_id": topic["template_id"]}
    assert (await robin.request("GET", options)).json()["is_available"] is False


async def test_topic_of_another_person_or_workspace_is_unknown(quizzes: Quizzes) -> None:
    reports = quizzes.reports
    robin, mallory = await reports.person("robin"), await reports.person("mallory")
    session_id = await reports.report(robin, levels=WEAK)
    topic_id = (await reports.get_context(session_id)).template.topics[0].id

    for topic in (
        {"session_id": session_id, "topic_id": topic_id},
        {"session_id": str(uuid4()), "topic_id": topic_id},
    ):
        assert answer(await quizzes.create(mallory, topic=topic)) == (404, "QUIZ_TOPIC_NOT_FOUND")
    assert await quizzes.used(mallory) == 0


async def test_rules_of_the_plan_and_of_the_organization(quizzes: Quizzes) -> None:
    reports = quizzes.reports
    newcomer = await reports.person("newcomer", verified=False)
    assert answer(await quizzes.create(newcomer)) == (403, "EMAIL_NOT_VERIFIED")
    owner = await reports.person("alice")
    acme = await reports.organization(owner)
    assert answer(await quizzes.create(owner, acme)) == (403, "SELF_TRAINING_DISABLED")
    options = (await owner.request("GET", f"/workspaces/{acme}/quiz-options")).json()
    assert options["is_available"] is False
    unpaid = await reports.organization(owner, "Unpaid", seats=None)
    await reports.allow_self_training(unpaid, owner)
    assert answer(await quizzes.create(owner, unpaid)) == (409, "PLAN_REQUIRED")
    assert await reports.query("SELECT 1 FROM quizzes") == []


async def test_packs_give_no_quizzes(quizzes: Quizzes) -> None:
    robin = await quizzes.reports.person("robin")
    await quizzes.created(robin)
    await quizzes.reports.query(
        "INSERT INTO interview_packs (id, workspace_id, payment_id, interviews, purchased_at, expires_at)"
        " VALUES (gen_random_uuid(), :id, 'pi_1', 10, now(), now() + interval '1 year')",
        id=UUID(await quizzes.reports.personal(robin)),
    )
    assert answer(await quizzes.create(robin)) == LIMIT
    [pack] = await quizzes.reports.query("SELECT used, reserved FROM interview_packs")
    assert tuple(pack) == (0, 0)


@pytest.mark.parametrize(
    "changes",
    [
        {"topic": {"title": " x "}},
        {"topic": {"title": "a\nb"}},
        {"topic": {"title": "Python", "topic_id": "x"}},
        {"question_count": 2},
        {"question_count": 11},
        {"level": "expert"},
    ],
)
async def test_wrong_request_creates_nothing(quizzes: Quizzes, changes: dict[str, Any]) -> None:
    robin: Session = await quizzes.reports.person("robin")
    assert (await quizzes.create(robin, **changes)).status_code == 422
