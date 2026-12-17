"""Routes of the platform team. An administrator of an organization gets 403 here."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Response
from pydantic import BaseModel

from platform_core.assessment.application.feedback import ListFeedback, OpenTranscript
from platform_core.assessment.application.interfaces import FeedbackEntry
from platform_core.identity.public import PlatformAdmin


class FeedbackEntryResponse(BaseModel):
    id: UUID
    workspace_id: UUID
    user_id: UUID
    session_id: UUID
    assessment_id: UUID
    overall_score: int | None
    is_partial: bool | None
    comment: str
    transcript_access_granted: bool
    created_at: datetime

    @classmethod
    def from_entry(cls, entry: FeedbackEntry) -> "FeedbackEntryResponse":
        feedback, assessment = entry.feedback, entry.assessment
        return cls(
            id=feedback.id,
            workspace_id=assessment.workspace_id,
            user_id=feedback.user_id,
            session_id=assessment.session_id,
            assessment_id=assessment.id,
            overall_score=assessment.overall_score,
            is_partial=assessment.is_partial,
            comment=feedback.comment,
            transcript_access_granted=feedback.transcript_access_granted,
            created_at=feedback.created_at,
        )


class FeedbackListResponse(BaseModel):
    feedback: list[FeedbackEntryResponse]
    total: int


class TranscriptMessageResponse(BaseModel):
    role: Literal["interviewer", "candidate"]
    text: str
    is_skipped: bool


class TranscriptResponse(BaseModel):
    messages: list[TranscriptMessageResponse]


def create_feedback_admin_router(list_feedback: ListFeedback, open_transcript: OpenTranscript) -> APIRouter:
    router = APIRouter(prefix="/assessments/admin/feedback", tags=["Report administration"])

    @router.get("", responses={403: {"description": "Only for the platform team"}})
    async def get_feedback(
        _: PlatformAdmin,
        page: Annotated[int, Query(ge=1)] = 1,
        limit: Annotated[int, Query(ge=1, le=100)] = 30,
    ) -> FeedbackListResponse:
        """Return the complaints about the reports, the newest first."""
        found, total = await list_feedback(page=page, limit=limit)
        return FeedbackListResponse(feedback=[FeedbackEntryResponse.from_entry(item) for item in found], total=total)

    @router.get(
        "/{feedback_id}/transcript",
        responses={
            403: {"description": "Only for the platform team and only with the permission of the author"},
            404: {"description": "Unknown feedback, or the transcript is deleted"},
            503: {"description": "Interview Runtime does not answer"},
        },
    )
    async def get_transcript(feedback_id: UUID, admin: PlatformAdmin, response: Response) -> TranscriptResponse:
        """Open the transcript that the author has permitted to read. Every opening is recorded in the audit."""
        messages = await open_transcript(feedback_id, actor_user_id=admin.user_id)
        response.headers["Cache-Control"] = "no-store"
        return TranscriptResponse(
            messages=[TranscriptMessageResponse.model_validate(item, from_attributes=True) for item in messages]
        )

    return router
