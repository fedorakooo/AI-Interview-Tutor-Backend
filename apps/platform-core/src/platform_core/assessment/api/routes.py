from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter
from pydantic import BaseModel, Field, StringConstraints

from platform_core.assessment.application.feedback import LeaveFeedback
from platform_core.assessment.application.history import GetOwnFeedback
from platform_core.identity.public import CurrentUser
from platform_core.workspaces.public import ACCESS_RESPONSES

RESPONSES: dict[int | str, dict[str, Any]] = {
    **ACCESS_RESPONSES,
    409: {"description": "The report is not ready (REPORT_NOT_READY)"},
}


class FeedbackRequest(BaseModel):
    # PostgreSQL cannot store the NUL character.
    comment: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000, pattern=r"^[^\x00]*$")
    ]
    transcript_access_granted: bool = Field(
        default=False, description="Lets the platform team read the transcript of this interview"
    )


class FeedbackResponse(BaseModel):
    id: UUID
    comment: str
    transcript_access_granted: bool
    created_at: datetime


def create_feedback_router(leave_feedback: LeaveFeedback, get_feedback: GetOwnFeedback) -> APIRouter:
    router = APIRouter(prefix="/workspaces/{workspace_id}/interview-sessions", tags=["Reports"])

    @router.put("/{session_id}/report-feedback", responses=RESPONSES)
    async def put_report_feedback(
        workspace_id: UUID, session_id: UUID, user: CurrentUser, body: FeedbackRequest
    ) -> FeedbackResponse:
        """Tell the platform team that the own report is wrong. The scores stay as they are.

        Another request replaces the comment and the permission.
        """
        feedback = await leave_feedback(
            workspace_id,
            session_id,
            user.user_id,
            comment=body.comment,
            transcript_access_granted=body.transcript_access_granted,
        )
        return FeedbackResponse.model_validate(feedback, from_attributes=True)

    @router.get("/{session_id}/report-feedback", responses=ACCESS_RESPONSES)
    async def get_report_feedback(workspace_id: UUID, session_id: UUID, user: CurrentUser) -> FeedbackResponse:
        """Return the own complaint, with the permission to read the transcript as it is now."""
        feedback = await get_feedback(workspace_id, user.user_id, session_id)
        return FeedbackResponse.model_validate(feedback, from_attributes=True)

    return router
