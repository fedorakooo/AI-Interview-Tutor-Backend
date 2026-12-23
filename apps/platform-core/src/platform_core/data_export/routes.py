from datetime import datetime

from fastapi import APIRouter, Response
from pydantic import BaseModel, Field

from platform_core.data_export.entities import DataExport, ExportStatus
from platform_core.data_export.use_cases import ZIP, CreateExportLink, DownloadExport, GetExport, RequestExport
from platform_core.identity.public import CurrentUser


class DataExportResponse(BaseModel):
    status: ExportStatus
    requested_at: datetime
    expires_at: datetime | None = Field(description="The copy is deleted at this time. Empty while it is being made")

    @classmethod
    def from_export(cls, export: DataExport) -> "DataExportResponse":
        return cls(status=export.status, requested_at=export.requested_at, expires_at=export.expires_at)


class DataExportLinkResponse(BaseModel):
    path: str = Field(description="The address of the file on this server. It works without a sign-in")
    expires_at: datetime


def create_data_export_router(
    request_export: RequestExport,
    get_export: GetExport,
    create_link: CreateExportLink,
    download_export: DownloadExport,
    prefix: str,
) -> APIRouter:
    """``prefix`` is the path of the API, which the link has to repeat."""
    router = APIRouter(prefix=prefix, tags=["Data export"])

    @router.post("/user/me/data-export", status_code=202)
    async def request_my_data(user: CurrentUser) -> DataExportResponse:
        """Make a copy of the personal data. It replaces the previous one."""
        return DataExportResponse.from_export(await request_export(user.user_id))

    @router.get("/user/me/data-export", responses={404: {"description": "Nothing was requested, or it has expired"}})
    async def get_my_data_export(user: CurrentUser) -> DataExportResponse:
        return DataExportResponse.from_export(await get_export(user.user_id))

    @router.post(
        "/user/me/data-export/link",
        status_code=201,
        responses={
            404: {"description": "Nothing was requested, or it has expired"},
            409: {"description": "The copy is not ready (DATA_EXPORT_NOT_READY)"},
        },
    )
    async def create_my_data_link(user: CurrentUser, response: Response) -> DataExportLinkResponse:
        """Return a link to the file for a few minutes. A new link replaces the previous one."""
        link = await create_link(user.user_id)
        response.headers["Cache-Control"] = "no-store"
        return DataExportLinkResponse(path=f"{prefix}/user/data-export/{link.token}", expires_at=link.expires_at)

    @router.get(
        "/user/data-export/{token}",
        response_class=Response,
        responses={
            200: {"content": {ZIP: {}}, "description": "A ZIP archive with data.json and the files of the CVs"},
            404: {"description": "The link is wrong or too old"},
            503: {"description": "The file storage did not answer (DATA_EXPORT_UNAVAILABLE)"},
        },
    )
    async def download_data(token: str) -> Response:
        return Response(
            await download_export(token),
            media_type=ZIP,
            headers={
                "Cache-Control": "no-store",
                "Content-Disposition": 'attachment; filename="ai-interview-tutor-data.zip"',
            },
        )

    return router
