from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Header, Response
from shared_models.interview import InterviewContext

from platform_core.identity.public import CurrentUser
from platform_core.platform.http.internal import InternalServiceGuard
from platform_core.training.api.schemas import ConnectionTokenResponse, SessionRequest, SessionResponse
from platform_core.training.application.erasure import DeleteInterview
from platform_core.training.application.interfaces import NewInterviewSession
from platform_core.training.application.sessions import GetSessionContext, IssueConnectionToken, StartSession
from platform_core.workspaces.public import ACCESS_RESPONSES

IdempotencyKey = Annotated[
    str,
    Header(
        alias="Idempotency-Key",
        min_length=1,
        max_length=255,
        description="A new random value for every new interview. A repeated request with it returns the same session.",
    ),
]
CREATE_RESPONSES: dict[int | str, dict[str, Any]] = {
    200: {"model": SessionResponse, "description": "The session that the first request with this key created"},
    403: {
        "description": "The role does not allow it, the organization has turned self-training off"
        " (SELF_TRAINING_DISABLED) or the trial needs a verified email (EMAIL_NOT_VERIFIED)"
    },
    404: {"description": "Unknown workspace, template version or CV"},
    409: {
        "description": "Another interview is active: its id is in active_session_id (INTERVIEW_SESSION_ACTIVE)."
        " The CV is not analyzed (CV_NOT_READY) or has no consent (CV_CONSENT_REQUIRED). The template is in the"
        " archive. The interviews are used up (USAGE_LIMIT_EXCEEDED) or there is no plan (PLAN_REQUIRED). The key"
        " belongs to another request (IDEMPOTENCY_KEY_REUSED)"
    },
}
TOKEN_RESPONSES: dict[int | str, dict[str, Any]] = {
    **ACCESS_RESPONSES,
    409: {"description": "INTERVIEW_SESSION_EXPIRED or INTERVIEW_SESSION_FINISHED"},
}
DELETE_RESPONSES: dict[int | str, dict[str, Any]] = {
    403: {"description": "An organization keeps the results of its members (INTERVIEW_KEPT_BY_ORGANIZATION)"},
    404: {"description": "Unknown workspace or interview"},
    409: {"description": "The interview has not ended (INTERVIEW_SESSION_NOT_FINISHED)"},
}


def create_sessions_router(
    start_session: StartSession, issue_token: IssueConnectionToken, delete_interview: DeleteInterview
) -> APIRouter:
    router = APIRouter(prefix="/workspaces/{workspace_id}/interview-sessions", tags=["Interview sessions"])

    @router.post("", status_code=201, responses=CREATE_RESPONSES)
    async def create_session(
        workspace_id: UUID, user: CurrentUser, body: SessionRequest, key: IdempotencyKey, response: Response
    ) -> SessionResponse:
        """Prepare an interview. It must start before ``start_deadline``, or it returns to the limit."""
        created = await start_session(
            NewInterviewSession(
                workspace_id=workspace_id,
                user_id=user.user_id,
                idempotency_key=key,
                template_version_id=body.template_version_id,
                level=body.level,
                language=body.language,
                cv_id=body.cv_id,
            )
        )
        if not created.is_new:
            response.status_code = 200
        return SessionResponse.model_validate(created, from_attributes=True)

    @router.post("/{session_id}/connection-token", responses=TOKEN_RESPONSES)
    async def create_connection_token(
        workspace_id: UUID, session_id: UUID, user: CurrentUser, response: Response
    ) -> ConnectionTokenResponse:
        """Return a token for the first message of the interview WebSocket. Never put it into an address."""
        issued = await issue_token(workspace_id, user.user_id, session_id)
        response.headers["Cache-Control"] = "no-store"
        return ConnectionTokenResponse(token=issued.token, expires_at=issued.expires_at)

    @router.delete("/{session_id}", status_code=204, responses=DELETE_RESPONSES)
    async def delete_session(workspace_id: UUID, session_id: UUID, user: CurrentUser) -> None:
        """Delete an own interview of the personal workspace with its transcript and report. It still counts as used."""
        await delete_interview(workspace_id, user.user_id, session_id)

    return router


def create_internal_sessions_router(get_context: GetSessionContext, guard: InternalServiceGuard) -> APIRouter:
    """For Interview Runtime only. The gateway does not route /api/internal."""
    router = APIRouter(
        prefix="/api/internal/interview-sessions",
        tags=["Internal"],
        dependencies=[guard.dependency],
        responses={401: {"description": "The token of the internal services is missing or wrong"}},
    )

    @router.get(
        "/{session_id}/context",
        responses={
            404: {"description": "Unknown or erased session, or the person may not take part any more"},
            409: {"description": "The interview did not start in time"},
        },
    )
    async def get_session_context(session_id: UUID) -> InterviewContext:
        return await get_context(session_id)

    return router
