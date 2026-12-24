from uuid import UUID

import pytest
from contracts.messaging import (
    CoveredPoint,
    GeneratedQuestion,
    QuizAnswerCheckRequested,
    QuizAnswerInput,
    QuizInput,
    QuizRequested,
)
from src.application.errors import TaskGoneError, WritingError
from src.application.interfaces import CheckedAnswer, IAnswerChecker, IQuizSource, IQuizWriter, WrittenQuiz
from src.application.quiz_tasks import CheckQuizAnswer, WriteQuiz

from tests.fakes import CALL, FakePublisher
from tests.unit_tests.test_quiz_agents import ANSWER, QUIZ

CARD = GeneratedQuestion(type="flashcard", prompt="GIL", reference_answer="Global interpreter lock")
TIMEOUT = WritingError("AI_TIMEOUT", retryable=True, calls=[CALL])


class FakeQuizzes(IQuizSource, IQuizWriter, IAnswerChecker):
    """Platform Core and the model in one object. ``error`` is of the model."""

    def __init__(self, error: Exception | None = None, *, is_gone: bool = False) -> None:
        self.error = error
        self.is_gone = is_gone

    async def get_quiz(self, quiz_id: UUID) -> QuizInput:
        if self.is_gone:
            raise TaskGoneError()
        return QUIZ

    async def get_answer(self, attempt_id: UUID) -> QuizAnswerInput:
        if self.is_gone:
            raise TaskGoneError()
        return ANSWER

    async def write(self, quiz: QuizInput) -> WrittenQuiz:
        if self.error:
            raise self.error
        return WrittenQuiz([CARD], "quiz-1", "openai:test", (CALL,))

    async def check(self, given: QuizAnswerInput) -> CheckedAnswer:
        if self.error:
            raise self.error
        return CheckedAnswer(
            [CoveredPoint(point=1, quote="fixed")], ["slow"], "Good.", "check-1", "openai:test", (CALL,)
        )


async def run(name: str, fake: FakeQuizzes, *, is_last_attempt: bool = False) -> FakePublisher:
    publisher = FakePublisher()
    try:
        if name == "quiz":
            task = QuizRequested(quiz_id=QUIZ.quiz_id)
            await WriteQuiz(fake, fake, publisher)(task, is_last_attempt=is_last_attempt)
        else:
            check = QuizAnswerCheckRequested(attempt_id=ANSWER.attempt_id)
            await CheckQuizAnswer(fake, fake, publisher)(check, is_last_attempt=is_last_attempt)
    except Exception as error:
        publisher.error = error
    return publisher


BOTH = pytest.mark.parametrize(
    ("name", "completed", "failed", "workspace_id"),
    [
        ("quiz", "quiz.generated", "quiz.generation_failed", QUIZ.workspace_id),
        ("answer", "quiz_answer.checked", "quiz_answer.check_failed", ANSWER.workspace_id),
    ],
)


@BOTH
async def test_result_and_its_cost_are_published(name: str, completed: str, failed: str, workspace_id: UUID) -> None:
    publisher = await run(name, FakeQuizzes())

    usage, result = publisher.events
    assert (publisher.error, usage.event_type, result.event_type) == (None, "model_usage.recorded", completed)
    assert usage.workspace_id == result.workspace_id == workspace_id
    # No interview is charged for a quiz.
    assert usage.payload.session_id is None
    if name == "answer":
        assert result.payload.false_statements == ["slow"]


@BOTH
async def test_failure_is_published_once_when_it_is_final(
    name: str, completed: str, failed: str, workspace_id: UUID
) -> None:
    first = await run(name, FakeQuizzes(TIMEOUT))
    assert ([item.event_type for item in first.events], first.error) == (["model_usage.recorded"], TIMEOUT)

    last = await run(name, FakeQuizzes(TIMEOUT), is_last_attempt=True)
    assert [item.event_type for item in last.events] == ["model_usage.recorded", failed]
    assert last.events[-1].payload.error_code == "AI_TIMEOUT"

    lasting = await run(name, FakeQuizzes(WritingError("AI_CONFIGURATION", retryable=False)))
    assert ([item.event_type for item in lasting.events], lasting.error) == ([failed], None)

    unknown = await run(name, FakeQuizzes(RuntimeError("secret text")), is_last_attempt=True)
    assert unknown.events[-1].payload.error_code == "QUIZ_ERROR"


@BOTH
async def test_deleted_task_costs_nothing(name: str, completed: str, failed: str, workspace_id: UUID) -> None:
    publisher = await run(name, FakeQuizzes(is_gone=True), is_last_attempt=True)
    assert (publisher.events, publisher.error) == ([], None)
