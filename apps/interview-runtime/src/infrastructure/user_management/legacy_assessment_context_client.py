from uuid import UUID

import httpx
from pydantic import ValidationError
from shared_models.assessment import AssessmentContext

from src.domain.exceptions.interview_context_errors import (
    InterviewContextNotFoundError,
    InterviewContextUnavailableError,
    InterviewNotReadyError,
)
from src.domain.exceptions.invalid_value_errors import InvalidDomainValueError
from src.domain.interfaces.clients.interview_context_client import IInterviewContextClient
from src.domain.value_objects.interview_context import InterviewContext
from src.infrastructure.mappers.legacy_assessment_context_mapper import LegacyAssessmentContextMapper


# TEMP(step-5.12): reads the context of an old assessment attempt from user management.
class LegacyAssessmentContextClient(IInterviewContextClient):
    def __init__(self, client: httpx.AsyncClient, base_url: str, service_token: str) -> None:
        self._client = client
        self._base_url = base_url.rstrip("/")
        self._service_token = service_token

    async def get_context(self, session_id: UUID) -> InterviewContext:
        url = f"{self._base_url}/api/internal/assessment-attempts/{session_id}/context"
        try:
            response = await self._client.get(url, headers={"X-Internal-Service-Token": self._service_token})
        except httpx.HTTPError as exc:
            raise InterviewContextUnavailableError() from exc

        if response.status_code == httpx.codes.NOT_FOUND:
            raise InterviewContextNotFoundError()
        if response.status_code == httpx.codes.CONFLICT:
            raise InterviewNotReadyError()
        if response.status_code != httpx.codes.OK:
            raise InterviewContextUnavailableError()
        try:
            return LegacyAssessmentContextMapper.to_domain(AssessmentContext.model_validate_json(response.content))
        except (ValidationError, InvalidDomainValueError) as exc:
            raise InterviewContextUnavailableError() from exc
