from collections.abc import Callable
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr
from src.adapters.platform_core import PlatformCoreTasks, create_client
from src.application.errors import TaskGoneError, WritingError
from src.config import PlatformCoreSettings

from tests.fakes import QUOTE, TEXT_TASK, make_report
from tests.unit_tests.test_quiz_agents import ANSWER, QUIZ


def source(handler: Callable[[httpx.Request], httpx.Response]) -> PlatformCoreTasks:
    return PlatformCoreTasks(httpx.AsyncClient(base_url="http://core", transport=httpx.MockTransport(handler)))


async def test_input_is_read_from_the_internal_api() -> None:
    report = make_report()
    paths = []

    def answer(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        return httpx.Response(200, text=report.model_dump_json())

    assert await source(answer).get_input(report.assessment_id) == report
    assert paths == [f"/api/internal/assessments/{report.assessment_id}/report-texts-input"]


async def test_text_task_is_read_from_the_internal_api() -> None:
    paths = []

    def answer(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        return httpx.Response(200, text=TEXT_TASK.model_dump_json())

    assert await source(answer).get_text_task(TEXT_TASK.task_id) == TEXT_TASK
    assert paths == [f"/api/internal/text-tasks/{TEXT_TASK.task_id}"]


async def test_inputs_of_the_quizzes_are_read_from_the_internal_api() -> None:
    inputs = {
        f"/api/internal/quizzes/{QUIZ.quiz_id}/generation-input": QUIZ,
        f"/api/internal/quiz-attempts/{ANSWER.attempt_id}/check-input": ANSWER,
    }
    tasks = source(lambda request: httpx.Response(200, text=inputs[request.url.path].model_dump_json()))

    assert await tasks.get_quiz(QUIZ.quiz_id) == QUIZ
    assert await tasks.get_answer(ANSWER.attempt_id) == ANSWER


async def test_client_sends_the_token_of_the_service() -> None:
    async with create_client(
        PlatformCoreSettings(url="http://core", internal_service_token=SecretStr("secret"))
    ) as client:
        assert client.headers["X-Internal-Service-Token"] == "secret"


async def test_missing_report_is_gone() -> None:
    with pytest.raises(TaskGoneError):
        await source(lambda request: httpx.Response(404)).get_input(uuid4())
    with pytest.raises(TaskGoneError):
        await source(lambda request: httpx.Response(404)).get_text_task(uuid4())


def refuse(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("refused", request=request)


@pytest.mark.parametrize(
    ("handler", "code"),
    [
        (refuse, "PLATFORM_CORE_UNAVAILABLE"),
        (lambda request: httpx.Response(503), "PLATFORM_CORE_HTTP_503"),
        (lambda request: httpx.Response(401), "PLATFORM_CORE_HTTP_401"),
        (lambda request: httpx.Response(200, json={"quotes": QUOTE}), "INVALID_INPUT"),
    ],
)
async def test_other_failures_are_repeated_and_quote_nobody(
    handler: Callable[[httpx.Request], httpx.Response], code: str
) -> None:
    with pytest.raises(WritingError) as caught:
        await source(handler).get_input(uuid4())

    assert (caught.value.code, caught.value.retryable, str(caught.value)) == (code, True, code)
    assert caught.value.__suppress_context__
