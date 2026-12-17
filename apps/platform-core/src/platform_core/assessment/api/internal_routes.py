from uuid import UUID

from fastapi import APIRouter
from shared_models.assessment import ReportTextsInput

from platform_core.assessment.application.texts import GetTextsInput
from platform_core.platform.http.internal import InternalServiceGuard


def create_internal_reports_router(get_input: GetTextsInput, guard: InternalServiceGuard) -> APIRouter:
    """For AI Processing Worker only. The gateway does not route /api/internal."""
    router = APIRouter(
        prefix="/api/internal/assessments",
        tags=["Internal"],
        dependencies=[guard.dependency],
        responses={401: {"description": "The token of the internal services is missing or wrong"}},
    )

    @router.get(
        "/{assessment_id}/report-texts-input",
        responses={404: {"description": "Unknown report, or it needs no texts any more"}},
    )
    async def get_report_texts_input(assessment_id: UUID) -> ReportTextsInput:
        return await get_input(assessment_id)

    return router
