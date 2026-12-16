"""For the other services only. The gateway does not route /api/internal."""

from collections.abc import Callable
from uuid import UUID

from fastapi import APIRouter
from shared_models.cv.analysis_view import CvAnalysisView
from shared_models.cv.cv_data import CVData
from shared_models.messaging.common import AnalysisStatus

from platform_core.candidate_profile.errors import CvNotFoundError
from platform_core.candidate_profile.unit_of_work import CandidateProfileUnitOfWork
from platform_core.platform.http.internal import InternalServiceGuard


def create_internal_cv_router(
    unit_of_work: Callable[[], CandidateProfileUnitOfWork], guard: InternalServiceGuard
) -> APIRouter:
    router = APIRouter(
        prefix="/api/internal/cv-analyses",
        tags=["Internal"],
        dependencies=[guard.dependency],
        responses={401: {"description": "The token of the internal services is missing or wrong"}},
    )

    @router.get("/{correlation_id}", responses={404: {"description": "Unknown, deleted or erased CV"}})
    async def get_analysis(correlation_id: UUID) -> CvAnalysisView:
        async with unit_of_work() as uow:
            cv = await uow.cvs.get_by_correlation_id(correlation_id)
            if cv is not None:
                status, data = AnalysisStatus(cv.status), cv.data
            else:
                status, data = AnalysisStatus.COMPLETED, await uow.legacy_results.get_data(correlation_id)
                if data is None:
                    raise CvNotFoundError()
        # An interview does not need the name, so it does not leave Core.
        found = CVData.model_validate({**data, "user_name": None}) if data is not None else None
        return CvAnalysisView(correlation_id=correlation_id, status=status, cv=found)

    @router.delete("/{correlation_id}", status_code=204)
    async def erase_legacy_result(correlation_id: UUID) -> None:
        """TEMP(step-5.12): erase the result of the hiring flow together with the other data of an attempt."""
        async with unit_of_work() as uow:
            await uow.legacy_results.erase(correlation_id)

    return router
