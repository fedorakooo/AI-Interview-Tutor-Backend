from uuid import UUID

from fastapi import APIRouter, Response

from platform_core.identity.public import CurrentUser
from platform_core.knowledge.profile import GetKnowledgeProfile
from platform_core.knowledge.schemas import KnowledgeProfileResponse
from platform_core.workspaces.public import ACCESS_RESPONSES


def create_profile_router(get_profile: GetKnowledgeProfile) -> APIRouter:
    router = APIRouter(prefix="/workspaces/{workspace_id}/knowledge-profile", tags=["Knowledge profile"])

    @router.get("", responses=ACCESS_RESPONSES)
    async def get_knowledge_profile(
        workspace_id: UUID, user: CurrentUser, response: Response
    ) -> KnowledgeProfileResponse:
        """Return the own skills in this workspace with their level, change, gaps and evidence.

        Other workspaces never count, and nobody else can read the profile. A new report appears a little later.
        """
        skills = await get_profile(workspace_id, user.user_id)
        response.headers["Cache-Control"] = "no-store"
        return KnowledgeProfileResponse.from_skills(skills)

    return router
