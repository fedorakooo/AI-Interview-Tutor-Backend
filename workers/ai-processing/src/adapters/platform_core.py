from uuid import UUID

import httpx
from pydantic import BaseModel, ValidationError
from shared_models.assessment import ReportTextsInput
from shared_models.messaging import QuizAnswerInput, QuizInput, TextTaskInput

from src.application.errors import TaskGoneError, WritingError
from src.application.interfaces import IQuizSource, IReportSource, ITextSource
from src.config import PlatformCoreSettings


def create_client(settings: PlatformCoreSettings) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        base_url=settings.url,
        headers={"X-Internal-Service-Token": settings.internal_service_token.get_secret_value()},
        timeout=settings.timeout_seconds,
    )


class PlatformCoreTasks(IReportSource, ITextSource, IQuizSource):
    """The internal API of Platform Core. Its answers are about a person, so no error repeats them."""

    def __init__(self, client: httpx.AsyncClient) -> None:
        self._client = client

    async def get_input(self, assessment_id: UUID) -> ReportTextsInput:
        return await self._get(f"/api/internal/assessments/{assessment_id}/report-texts-input", ReportTextsInput)

    async def get_text_task(self, task_id: UUID) -> TextTaskInput:
        return await self._get(f"/api/internal/text-tasks/{task_id}", TextTaskInput)

    async def get_quiz(self, quiz_id: UUID) -> QuizInput:
        return await self._get(f"/api/internal/quizzes/{quiz_id}/generation-input", QuizInput)

    async def get_answer(self, attempt_id: UUID) -> QuizAnswerInput:
        return await self._get(f"/api/internal/quiz-attempts/{attempt_id}/check-input", QuizAnswerInput)

    async def _get[InputT: BaseModel](self, path: str, model: type[InputT]) -> InputT:
        try:
            response = await self._client.get(path)
        except httpx.HTTPError:
            raise WritingError("PLATFORM_CORE_UNAVAILABLE", retryable=True) from None
        if response.status_code == httpx.codes.NOT_FOUND:
            raise TaskGoneError()
        if response.status_code != httpx.codes.OK:
            raise WritingError(f"PLATFORM_CORE_HTTP_{response.status_code}", retryable=True) from None
        try:
            return model.model_validate_json(response.content)
        except ValidationError:
            raise WritingError("INVALID_INPUT", retryable=True) from None
