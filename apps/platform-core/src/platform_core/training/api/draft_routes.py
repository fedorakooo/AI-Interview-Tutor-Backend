from typing import Any
from uuid import UUID

from fastapi import APIRouter, Response

from platform_core.identity.public import CurrentUser
from platform_core.training.api.schemas import (
    IdempotencyKey,
    InterviewDraftRequest,
    InterviewDraftResponse,
    SessionFromDraftRequest,
    SessionResponse,
)
from platform_core.training.api.session_routes import CREATE_RESPONSES
from platform_core.training.application.interfaces import DraftChoice, NewInterviewSession
from platform_core.training.application.interview_drafts import DraftInterview
from platform_core.training.application.sessions import StartSession

DRAFT_RESPONSES: dict[int | str, dict[str, Any]] = {
    403: CREATE_RESPONSES[403],
    404: {"description": "Workspace not found"},
    409: {"description": "The interviews are used up (USAGE_LIMIT_EXCEEDED) or there is no plan (PLAN_REQUIRED)"},
    422: {
        "description": "The text is empty (INTERVIEW_TEXT_EMPTY), longer than 20000 characters"
        " (INTERVIEW_TEXT_TOO_LONG) or gives no topics (TRAINING_TEMPLATE_TEXT_UNSUITABLE). Other wrong input has"
        " the code VALIDATION_ERROR"
    },
    429: {"description": "Too many drafts (DRAFT_LIMIT_REACHED). The next one is possible at available_at"},
    503: {"description": "The model gave no answer (TRAINING_TEMPLATE_DRAFT_UNAVAILABLE)"},
}
START_RESPONSES: dict[int | str, dict[str, Any]] = {
    **CREATE_RESPONSES,
    404: {
        "description": "Unknown workspace or CV. The draft is unknown, has expired or has already started an"
        " interview (INTERVIEW_DRAFT_NOT_FOUND)"
    },
    422: {"description": "Wrong input, or a topic that the draft does not have (INTERVIEW_DRAFT_TOPIC_UNKNOWN)"},
}


def create_interview_drafts_router(draft_interview: DraftInterview, start_session: StartSession) -> APIRouter:
    router = APIRouter(prefix="/workspaces/{workspace_id}/interview-drafts", tags=["Interview sessions"])

    @router.post("", status_code=201, responses=DRAFT_RESPONSES)
    async def create_interview_draft(
        workspace_id: UUID, user: CurrentUser, body: InterviewDraftRequest
    ) -> InterviewDraftResponse:
        """Propose the topics of an interview for the description of a job. It takes up to 50 seconds.

        The text is not stored. The draft can start one interview before ``expires_at``. It uses none by itself.
        """
        draft = await draft_interview(workspace_id, user.user_id, body.to_request())
        return InterviewDraftResponse.from_draft(draft)

    @router.post("/{draft_id}/interview-session", status_code=201, responses=START_RESPONSES)
    async def create_session_from_draft(
        workspace_id: UUID,
        draft_id: UUID,
        user: CurrentUser,
        body: SessionFromDraftRequest,
        key: IdempotencyKey,
        response: Response,
    ) -> SessionResponse:
        """Prepare an interview about the topics that the person keeps. The level and the language are in the draft."""
        created = await start_session(
            NewInterviewSession(
                workspace_id=workspace_id,
                user_id=user.user_id,
                idempotency_key=key,
                draft=DraftChoice(draft_id, frozenset(body.topic_ids)),
                cv_id=body.cv_id,
            )
        )
        if not created.is_new:
            response.status_code = 200
        return SessionResponse.model_validate(created, from_attributes=True)

    return router
