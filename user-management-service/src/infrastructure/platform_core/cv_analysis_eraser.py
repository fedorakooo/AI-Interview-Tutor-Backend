from uuid import UUID

import httpx

from src.domain.exceptions.cv_analysis_errors import CvAnalysisErasureError
from src.domain.interfaces.reports.cv_analysis_eraser import ICvAnalysisEraser


class PlatformCoreCvAnalysisEraser(ICvAnalysisEraser):
    def __init__(
        self,
        base_url: str,
        service_token: str,
        timeout_seconds: float,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._service_token = service_token
        self._timeout = timeout_seconds
        self._transport = transport

    async def erase(self, cv_correlation_id: UUID) -> None:
        try:
            async with httpx.AsyncClient(timeout=self._timeout, transport=self._transport) as client:
                response = await client.delete(
                    f"{self._base_url}/api/internal/cv-analyses/{cv_correlation_id}",
                    headers={"X-Internal-Service-Token": self._service_token},
                )
        except httpx.HTTPError as error:
            raise CvAnalysisErasureError() from error
        if response.status_code != httpx.codes.NO_CONTENT:
            raise CvAnalysisErasureError()
