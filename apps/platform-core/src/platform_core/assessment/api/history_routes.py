from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Query, Response

from platform_core.assessment.api.schemas import (
    InterviewListResponse,
    InterviewResponse,
    ReportResponse,
    TranscriptResponse,
)
from platform_core.assessment.application.history import GetInterview, GetOwnTranscript, GetReport, ListInterviews
from platform_core.identity.public import CurrentUser
from platform_core.platform.pagination import Cursor
from platform_core.workspaces.public import ACCESS_RESPONSES

LIST_RESPONSES: dict[int | str, dict[str, Any]] = {
    **ACCESS_RESPONSES,
    422: {"description": "The cursor is not from a previous answer (CURSOR_INVALID)"},
}
TRANSCRIPT_RESPONSES: dict[int | str, dict[str, Any]] = {
    **ACCESS_RESPONSES,
    409: {"description": "The interview has not ended, or it ended without a result (TRANSCRIPT_NOT_READY)"},
    503: {"description": "Interview Runtime does not answer (TRANSCRIPT_UNAVAILABLE)"},
}


def create_history_router(
    list_interviews: ListInterviews,
    get_interview: GetInterview,
    get_report: GetReport,
    get_transcript: GetOwnTranscript,
) -> APIRouter:
    router = APIRouter(prefix="/workspaces/{workspace_id}/interview-sessions", tags=["Interview history"])

    @router.get("", responses=LIST_RESPONSES)
    async def get_interviews(
        workspace_id: UUID,
        user: CurrentUser,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        cursor: Annotated[str | None, Query(max_length=200, description="next_cursor of the previous page")] = None,
    ) -> InterviewListResponse:
        """Return the own interviews in this workspace, the newest first. Nobody sees the ones of other people."""
        after = Cursor.decode(cursor) if cursor is not None else None
        page = await list_interviews(workspace_id, user.user_id, limit=limit, after=after)
        return InterviewListResponse.from_page(page)

    @router.get("/{session_id}", responses=ACCESS_RESPONSES)
    async def get_one_interview(workspace_id: UUID, session_id: UUID, user: CurrentUser) -> InterviewResponse:
        return InterviewResponse.from_entry(await get_interview(workspace_id, user.user_id, session_id))

    @router.get("/{session_id}/report", responses=ACCESS_RESPONSES)
    async def get_own_report(
        workspace_id: UUID, session_id: UUID, user: CurrentUser, response: Response
    ) -> ReportResponse:
        """Return the own report. The scores can be read from the status ``generating`` on."""
        report = await get_report(workspace_id, user.user_id, session_id)
        response.headers["Cache-Control"] = "no-store"
        return ReportResponse.from_report(report)

    @router.get("/{session_id}/transcript", responses=TRANSCRIPT_RESPONSES)
    async def get_own_transcript(
        workspace_id: UUID, session_id: UUID, user: CurrentUser, response: Response
    ) -> TranscriptResponse:
        messages = await get_transcript(workspace_id, user.user_id, session_id)
        response.headers["Cache-Control"] = "no-store"
        return TranscriptResponse.from_messages(messages)

    return router
