from uuid import UUID

import httpx
from pydantic import ValidationError
from shared_models.interview import InterviewContext as ContractInterviewContext

from src.domain.exceptions.interview_context_errors import (
    InterviewContextNotFoundError,
    InterviewContextUnavailableError,
    InterviewNotReadyError,
)
from src.domain.exceptions.invalid_value_errors import InvalidDomainValueError
from src.domain.interfaces.clients.interview_context_client import IInterviewContextClient
from src.domain.value_objects.interview_context import InterviewContext
from src.infrastructure.mappers.interview_context_mapper import InterviewContextMapper


class CoreInterviewContextClient(IInterviewContextClient):
    def __init__(self, client: httpx.AsyncClient, base_url: str, service_token: str) -> None:
        self._client = client
        self._base_url = base_url.rstrip("/")
        self._service_token = service_token

    async def get_context(self, session_id: UUID) -> InterviewContext:
        # Core starts to serve this route in step 5.3 of the migration plan. Until then it answers 404.
        url = f"{self._base_url}/api/internal/interview-sessions/{session_id}/context"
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
            return InterviewContextMapper.to_domain(ContractInterviewContext.model_validate_json(response.content))
        except (ValidationError, InvalidDomainValueError) as exc:
            raise InterviewContextUnavailableError() from exc
