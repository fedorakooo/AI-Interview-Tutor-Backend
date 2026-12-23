from typing import Any, Self
from uuid import UUID

from fastapi import APIRouter, Response
from pydantic import BaseModel, ConfigDict, Field
from shared_models.interview import InterviewLanguage, InterviewLevel

from platform_core.identity.public import CurrentUser
from platform_core.knowledge.adaptive import Proposal, Refusal
from platform_core.knowledge.adaptive_interviews import (
    AdaptiveInterviewUnavailableError,
    ChosenTopicReason,
    DraftAdaptiveInterview,
    GetTopicReasons,
    ProposeAdaptiveInterview,
    TopicReason,
)
from platform_core.platform.http.errors import ErrorResponse, ErrorTable
from platform_core.training.public import InterviewDraftResponse
from platform_core.workspaces.public import ACCESS_RESPONSES

KNOWLEDGE_ERRORS: ErrorTable = {
    AdaptiveInterviewUnavailableError: ErrorResponse(
        409, "ADAPTIVE_INTERVIEW_UNAVAILABLE", "Take a usual training", fields=("reason",)
    ),
}
DRAFT_RESPONSES: dict[int | str, dict[str, Any]] = {
    403: {"description": "The organization has turned self-training off (SELF_TRAINING_DISABLED)"},
    404: {"description": "Workspace not found"},
    409: {
        "description": "Offer a usual training (ADAPTIVE_INTERVIEW_UNAVAILABLE): reason is not_enough_data or no_gaps."
        " The interviews are used up (USAGE_LIMIT_EXCEEDED) or there is no plan (PLAN_REQUIRED)"
    },
    429: {"description": "Too many drafts (DRAFT_LIMIT_REACHED). The next one is possible at available_at"},
    503: {"description": "The model gave no answer (TRAINING_TEMPLATE_DRAFT_UNAVAILABLE)"},
}


class AdaptiveInterviewResponse(BaseModel):
    """Without ``topics`` the client offers a usual training, and ``refusal`` tells why."""

    is_available: bool
    refusal: Refusal | None
    topics: list[TopicReason]

    @classmethod
    def from_proposal(cls, proposal: Proposal) -> Self:
        return cls(
            is_available=proposal.refusal is None,
            refusal=proposal.refusal,
            topics=[TopicReason.from_skill(skill) for skill in proposal.skills],
        )


class AdaptiveInterviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    level: InterviewLevel
    language: InterviewLanguage


class AdaptiveInterviewDraftResponse(BaseModel):
    draft: InterviewDraftResponse = Field(description="It starts an interview like a draft from a pasted text")
    reasons: list[ChosenTopicReason]


class TopicReasonsResponse(BaseModel):
    reasons: list[ChosenTopicReason] = Field(description="Empty for an interview that is not adaptive")


def create_adaptive_router(
    propose: ProposeAdaptiveInterview, draft_interview: DraftAdaptiveInterview, get_reasons: GetTopicReasons
) -> APIRouter:
    router = APIRouter(prefix="/workspaces/{workspace_id}", tags=["Adaptive interview"])

    @router.get("/adaptive-interview", responses=ACCESS_RESPONSES)
    async def get_adaptive_interview(
        workspace_id: UUID, user: CurrentUser, response: Response
    ) -> AdaptiveInterviewResponse:
        """Return the topics that the own profile in this workspace gives now, and the reasons. Calls no model."""
        proposal = await propose(workspace_id, user.user_id)
        response.headers["Cache-Control"] = "no-store"
        return AdaptiveInterviewResponse.from_proposal(proposal)

    @router.post("/adaptive-interview", status_code=201, responses=DRAFT_RESPONSES)
    async def create_adaptive_interview(
        workspace_id: UUID, user: CurrentUser, body: AdaptiveInterviewRequest
    ) -> AdaptiveInterviewDraftResponse:
        """Prepare an interview about the gaps of the profile. It takes up to 50 seconds.

        A rule chooses the topics, and a model only writes what to ask about them. The draft uses no interview by
        itself. It counts in the same limit as the drafts from a pasted text.
        """
        draft, reasons = await draft_interview(workspace_id, user.user_id, body.level, body.language)
        return AdaptiveInterviewDraftResponse(draft=draft, reasons=reasons)

    @router.get("/interview-sessions/{session_id}/topic-reasons", responses=ACCESS_RESPONSES)
    async def get_topic_reasons(
        workspace_id: UUID, session_id: UUID, user: CurrentUser, response: Response
    ) -> TopicReasonsResponse:
        """Return why the topics of the own adaptive interview were chosen, as it was at that moment."""
        reasons = await get_reasons(workspace_id, user.user_id, session_id)
        response.headers["Cache-Control"] = "no-store"
        return TopicReasonsResponse(reasons=reasons)

    return router
