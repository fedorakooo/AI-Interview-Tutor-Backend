"""TEMP(step-5.12): the routes that the current frontend calls. They work with the personal workspace."""

from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, UploadFile
from pydantic import BaseModel

from platform_core.candidate_profile.documents.routes import FILE_RESPONSES, read_file
from platform_core.candidate_profile.documents.use_cases import ListCvs, UploadCv
from platform_core.candidate_profile.entities import CvStatus
from platform_core.identity.public import CurrentUser

# The frontend shows this text as it is.
FAILURES = {
    "INVALID_PDF": "The file is damaged or is not a PDF. Upload another file.",
    "FILE_EMPTY": "The file is empty. Upload another file.",
    "FILE_TOO_LARGE": "The file is larger than 10 MB. Upload a smaller file.",
    "EXTRACTION_EMPTY": "The file has no text that can be read. Upload a PDF with text.",
}
OTHER_FAILURE = "The CV was not analyzed. Try to upload it again."


class CVUploadAcceptedResponse(BaseModel):
    correlation_id: UUID
    status: str
    message: str = "CV upload accepted for analysis"


class CVStatusResponse(BaseModel):
    correlation_id: UUID
    status: CvStatus
    original_filename: str | None
    error_code: str | None
    error_message: str | None
    created_at: datetime
    updated_at: datetime


def create_legacy_cv_router(upload_cv: UploadCv, list_cvs: ListCvs) -> APIRouter:
    router = APIRouter(prefix="/user/me/cv", tags=["CV"], deprecated=True)

    @router.post(
        "/",
        status_code=202,
        responses={**FILE_RESPONSES, 409: {"description": "The user has 5 CVs already (CV_LIMIT_REACHED)"}},
    )
    async def upload(user: CurrentUser, file: UploadFile) -> CVUploadAcceptedResponse:
        cv = await upload_cv.to_personal_workspace(user.user_id, await read_file(file))
        return CVUploadAcceptedResponse(correlation_id=cv.correlation_id, status=cv.status)

    @router.get("/status", responses={404: {"description": "No CV upload found"}})
    async def get_status(user: CurrentUser, correlation_id: UUID | None = None) -> CVStatusResponse:
        """Without an id it is the newest CV."""
        cv = await list_cvs.get_from_personal_workspace(user.user_id, correlation_id)
        return CVStatusResponse(
            correlation_id=cv.correlation_id,
            status=cv.status,
            original_filename=cv.original_filename,
            error_code=cv.error_code,
            error_message=FAILURES.get(cv.error_code, OTHER_FAILURE) if cv.error_code else None,
            created_at=cv.created_at,
            updated_at=cv.updated_at,
        )

    return router
