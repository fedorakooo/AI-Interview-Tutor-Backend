from uuid import UUID

import httpx
from pydantic import ValidationError
from shared_models.assessment import ReportTextsInput

from src.application.errors import ReportGoneError, ReportTextsError
from src.application.interfaces import IReportSource
from src.config import PlatformCoreSettings


def create_client(settings: PlatformCoreSettings) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        base_url=settings.url,
        headers={"X-Internal-Service-Token": settings.internal_service_token.get_secret_value()},
        timeout=settings.timeout_seconds,
    )


class PlatformCoreReports(IReportSource):
    """The internal API of Platform Core. Its answers quote a person, so no error repeats them."""

    def __init__(self, client: httpx.AsyncClient) -> None:
        self._client = client

    async def get_input(self, assessment_id: UUID) -> ReportTextsInput:
        try:
            response = await self._client.get(f"/api/internal/assessments/{assessment_id}/report-texts-input")
        except httpx.HTTPError:
            raise ReportTextsError("PLATFORM_CORE_UNAVAILABLE", retryable=True) from None
        if response.status_code == httpx.codes.NOT_FOUND:
            raise ReportGoneError()
        if response.status_code != httpx.codes.OK:
            raise ReportTextsError(f"PLATFORM_CORE_HTTP_{response.status_code}", retryable=True) from None
        try:
            return ReportTextsInput.model_validate_json(response.content)
        except ValidationError:
            raise ReportTextsError("INVALID_INPUT", retryable=True) from None
