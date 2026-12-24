from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from functools import partial
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
import pytest_asyncio
from contracts.messaging.quiz_events import (
    CoveredPoint,
    GeneratedChoice,
    GeneratedQuestion,
    QuizAnswerChecked,
    QuizAnswerCheckedPayload,
    QuizAnswerCheckFailed,
    QuizAnswerCheckFailedPayload,
    QuizGenerated,
    QuizGeneratedPayload,
    QuizGenerationFailed,
    QuizGenerationFailedPayload,
)

from platform_core.platform.clock import utc_now
from platform_core.quizzes.generation import FailQuiz, FinishOverdueTasks
from platform_core.quizzes.module import QuizzesModule, build_quizzes
from platform_core.quizzes.unit_of_work import QuizzesUnitOfWork
from platform_core.quizzes.worker_requests import WorkerRequests
from tests.integration_tests.assessment.conftest import Reports, draft_models, reports
from tests.integration_tests.identity.conftest import Session
from tests.integration_tests.training.conftest import TOKEN

__all__ = ["draft_models", "reports"]

SECRET = "SECRET"
REFERENCE, EXPLANATION = f"{SECRET} reference", f"{SECRET} explanation"
RUBRIC = [f"{SECRET} point one", f"{SECRET} point two"]
QUESTIONS = [
    GeneratedQuestion(
        type="single_choice",
        prompt="Which one is mutable?",
        choices=[GeneratedChoice(text="list", is_correct=True), GeneratedChoice(text="tuple", is_correct=False)],
        explanation=EXPLANATION,
    ),
    GeneratedQuestion(
        type="multiple_choice",
        prompt="Which ones keep the order?",
        choices=[
            GeneratedChoice(text="list", is_correct=True),
            GeneratedChoice(text="tuple", is_correct=True),
            GeneratedChoice(text="set", is_correct=False),
        ],
        explanation=EXPLANATION,
    ),
    GeneratedQuestion(
        type="open_question",
        prompt="When is a tuple a better choice?",
        reference_answer=REFERENCE,
        rubric=RUBRIC,
        explanation=EXPLANATION,
    ),
    GeneratedQuestion(type="flashcard", prompt="GIL", reference_answer=REFERENCE),
]
TYPED = {"title": "Python basics"}


@dataclass
class QuizClock:
    """The application reads the clock of the test as soon as the test has one."""

    reports: Reports | None = None

    def __call__(self) -> datetime:
        return self.reports.now if self.reports else utc_now()


@dataclass
class Quizzes:
    reports: Reports
    clock: QuizClock
    module: QuizzesModule = field(init=False)

    def __post_init__(self) -> None:
        factory, usage = self.reports.session_factory, self.reports.quiz_usage
        self.module = build_quizzes(self.reports.settings, factory, factory, usage, self.clock)
        queues = self.reports.settings.rabbitmq
        requests = WorkerRequests(queues.quiz_writer_queue_name, queues.quiz_checker_queue_name)
        self.finish_overdue = FinishOverdueTasks(
            lambda: QuizzesUnitOfWork(factory), requests, FailQuiz(usage), self.clock
        )

    async def create(
        self, person: Session, workspace_id: str | None = None, key: str | None = None, **changes: Any
    ) -> httpx.Response:
        body = {"topic": TYPED, "level": "middle", "language": "en", "question_count": len(QUESTIONS), **changes}
        workspace_id = workspace_id or await self.reports.personal(person)
        return await person.request(
            "POST", f"/workspaces/{workspace_id}/quizzes", json=body, headers={"Idempotency-Key": key or uuid4().hex}
        )

    async def created(self, person: Session, workspace_id: str | None = None, **changes: Any) -> str:
        response = await self.create(person, workspace_id, **changes)
        assert response.status_code == 201, response.text
        return str(response.json()["id"])

    async def ready(self, person: Session, workspace_id: str | None = None, **changes: Any) -> dict[str, Any]:
        """Create a quiz with all types of questions and return it."""
        quiz_id = await self.created(person, workspace_id, **changes)
        await self.deliver(generated(quiz_id))
        return await self.get(person, quiz_id, workspace_id)

    async def get(self, person: Session, quiz_id: str, workspace_id: str | None = None) -> dict[str, Any]:
        workspace_id = workspace_id or await self.reports.personal(person)
        response = await person.request("GET", f"/workspaces/{workspace_id}/quizzes/{quiz_id}")
        assert response.status_code == 200, response.text
        assert response.headers["Cache-Control"] == "no-store"
        found: dict[str, Any] = response.json()
        return found

    async def answer(
        self, person: Session, question: dict[str, Any], key: str | None = None, **body: Any
    ) -> httpx.Response:
        return await person.request(
            "POST",
            f"/workspaces/{await self.reports.personal(person)}/quizzes/{question['quiz_id']}"
            f"/questions/{question['id']}/attempts",
            json=body,
            headers={"Idempotency-Key": key or uuid4().hex},
        )

    async def rate(self, person: Session, quiz_id: str, attempt_id: str, rating: str) -> httpx.Response:
        path = f"/workspaces/{await self.reports.personal(person)}/quizzes/{quiz_id}/attempts/{attempt_id}/rating"
        return await person.request("PUT", path, json={"rating": rating})

    async def deliver(self, *events: Any) -> None:
        """Handle the messages one after another. Without the inbox a repeat reaches the handler too."""
        handlers = {item.event_type: item.handle for item in self.module.subscription.handlers}
        for event in events:
            async with QuizzesUnitOfWork(self.reports.session_factory) as uow:
                await handlers[event.event_type](event, uow)

    async def used(self, person: Session) -> int:
        workspace_id = await self.reports.personal(person)
        response = await person.request("GET", f"/workspaces/{workspace_id}/billing/entitlements")
        return int(response.json()["quizzes"]["used"])

    async def tasks(self, queue: str) -> list[Any]:
        return await self.reports.query(
            "SELECT body FROM outbox_messages WHERE routing_key = :queue ORDER BY id", queue=queue
        )

    async def worker_input(self, path: str, token: str | None = TOKEN) -> httpx.Response:
        headers = {"X-Internal-Service-Token": token} if token else {}
        return await self.reports.identity.client.get(f"/api/internal/{path}", headers=headers)


def generated(quiz_id: str, questions: Sequence[GeneratedQuestion] = QUESTIONS) -> QuizGenerated:
    payload = QuizGeneratedPayload(
        quiz_id=UUID(quiz_id), questions=list(questions), prompt_version="quiz-1", model="openai:test"
    )
    return QuizGenerated(payload=payload)


def not_generated(quiz_id: str) -> QuizGenerationFailed:
    return QuizGenerationFailed(payload=QuizGenerationFailedPayload(quiz_id=UUID(quiz_id), error_code="AI_TIMEOUT"))


def checked(
    attempt_id: str, *covered: tuple[int, str], false_statements: Sequence[str] = (), feedback: str = "Good."
) -> QuizAnswerChecked:
    points = [CoveredPoint(point=point, quote=quote) for point, quote in covered]
    payload = QuizAnswerCheckedPayload(
        attempt_id=UUID(attempt_id),
        covered=points,
        false_statements=list(false_statements),
        feedback=feedback,
        prompt_version="c-1",
        model="openai:test",
    )
    return QuizAnswerChecked(payload=payload)


def not_checked(attempt_id: str) -> QuizAnswerCheckFailed:
    payload = QuizAnswerCheckFailedPayload(attempt_id=UUID(attempt_id), error_code="AI_TIMEOUT")
    return QuizAnswerCheckFailed(payload=payload)


def choose(question: dict[str, Any], *texts: str) -> list[str]:
    """Return the ids of these choices. Their order is random."""
    return [item["id"] for item in question["choices"] if item["text"] in texts]


@pytest.fixture
def quiz_clock(monkeypatch: pytest.MonkeyPatch) -> QuizClock:
    clock = QuizClock()
    monkeypatch.setattr("platform_core.container.build_quizzes", partial(build_quizzes, clock=clock))
    return clock


@pytest_asyncio.fixture
async def quizzes(quiz_clock: QuizClock, reports: Reports) -> Quizzes:
    quiz_clock.reports = reports
    return Quizzes(reports, quiz_clock)
