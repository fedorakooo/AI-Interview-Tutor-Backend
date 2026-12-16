from uuid import UUID

import httpx
from pydantic import ValidationError
from shared_models.cv import CvAnalysisView

from src.domain.exceptions.assessment_context_errors import AssessmentContextUnavailableError
from src.domain.interfaces.repositories.candidate_cv_repository import ICandidateCvRepository
from src.domain.value_objects.candidate_cv import CandidateCv
from src.infrastructure.mappers.candidate_cv_mapper import CandidateCvMapper


class CandidateCvClient(ICandidateCvRepository):
    def __init__(self, client: httpx.AsyncClient, base_url: str, service_token: str) -> None:
        self._client = client
        self._base_url = base_url.rstrip("/")
        self._service_token = service_token

    async def get(self, correlation_id: UUID) -> CandidateCv | None:
        url = f"{self._base_url}/api/internal/cv-analyses/{correlation_id}"
        try:
            response = await self._client.get(url, headers={"X-Internal-Service-Token": self._service_token})
        except httpx.HTTPError as exc:
            raise AssessmentContextUnavailableError() from exc

        if response.status_code == httpx.codes.NOT_FOUND:
            return None
        if response.status_code != httpx.codes.OK:
            raise AssessmentContextUnavailableError()
        try:
            view = CvAnalysisView.model_validate_json(response.content)
        except ValidationError as exc:
            raise AssessmentContextUnavailableError() from exc
        return CandidateCvMapper.to_domain(view.cv) if view.cv is not None else None
