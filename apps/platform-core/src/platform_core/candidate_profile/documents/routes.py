from datetime import datetime
from typing import Any
from uuid import UUID

from contracts.cv.cv_data import CVData
from fastapi import APIRouter, UploadFile
from pydantic import BaseModel, Field

from platform_core.candidate_profile.documents.use_cases import DeleteCv, GetCv, ListCvs, UploadCv
from platform_core.candidate_profile.entities import CvDocument, CvFile, CvStatus
from platform_core.candidate_profile.policies import MAX_FILE_BYTES
from platform_core.identity.public import CurrentUser
from platform_core.workspaces.public import ACCESS_RESPONSES

FILE_RESPONSES: dict[int | str, dict[str, Any]] = {
    400: {"description": "The file is empty (FILE_EMPTY) or not a PDF (INVALID_PDF)"},
    413: {"description": "The file is larger than 10 MB (FILE_TOO_LARGE)"},
    415: {"description": "The content type is not application/pdf (UNSUPPORTED_MEDIA_TYPE)"},
    503: {"description": "The file storage does not answer (S3_UPLOAD_FAILED)"},
}


class CvResponse(BaseModel):
    id: UUID = Field(description="CV document ID. Pass this value as cv_id when starting an interview.")
    correlation_id: UUID = Field(description="Links the CV analysis job to its result.")
    status: CvStatus
    original_filename: str | None
    error_code: str | None = Field(description="Set when the analysis failed, for example INVALID_PDF")
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_cv(cls, cv: CvDocument) -> "CvResponse":
        return cls.model_validate(cv, from_attributes=True)


class CvDetailResponse(CvResponse):
    data: CVData | None = Field(description="Set when the analysis is completed")


async def read_file(file: UploadFile) -> CvFile:
    """One extra byte is enough to see that the file is too large, so the rest is not read into the memory."""
    return CvFile(await file.read(MAX_FILE_BYTES + 1), file.content_type, file.filename)


def create_cvs_router(upload_cv: UploadCv, list_cvs: ListCvs, get_cv: GetCv, delete_cv: DeleteCv) -> APIRouter:
    """A user sees only their own CVs, whatever their role in the workspace is."""
    router = APIRouter(prefix="/workspaces/{workspace_id}/cvs", tags=["CV"])

    @router.post(
        "",
        status_code=202,
        responses={
            **ACCESS_RESPONSES,
            **FILE_RESPONSES,
            409: {"description": "No consent (CV_CONSENT_REQUIRED) or 5 CVs already (CV_LIMIT_REACHED)"},
        },
    )
    async def upload(workspace_id: UUID, user: CurrentUser, file: UploadFile) -> CvResponse:
        """Store a PDF and start its analysis. The result appears in the status."""
        return CvResponse.from_cv(await upload_cv(workspace_id, user.user_id, await read_file(file)))

    @router.get("", responses=ACCESS_RESPONSES)
    async def get_all(workspace_id: UUID, user: CurrentUser) -> list[CvResponse]:
        return [CvResponse.from_cv(cv) for cv in await list_cvs(workspace_id, user.user_id)]

    @router.get("/{cv_id}", responses=ACCESS_RESPONSES)
    async def get_one(workspace_id: UUID, cv_id: UUID, user: CurrentUser) -> CvDetailResponse:
        return CvDetailResponse.model_validate(await get_cv(workspace_id, user.user_id, cv_id), from_attributes=True)

    @router.delete("/{cv_id}", status_code=204, responses=ACCESS_RESPONSES)
    async def delete(workspace_id: UUID, cv_id: UUID, user: CurrentUser) -> None:
        """Delete the file and everything that was read from it."""
        await delete_cv(workspace_id, user.user_id, cv_id)

    return router
