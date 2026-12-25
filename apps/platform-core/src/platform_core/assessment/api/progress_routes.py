from uuid import UUID

from fastapi import APIRouter

from platform_core.assessment.api.schemas import TrainingProgressResponse
from platform_core.assessment.application.progress import GetTrainingProgress
from platform_core.identity.public import CurrentUser
from platform_core.workspaces.public import ACCESS_RESPONSES


def create_progress_router(get_progress: GetTrainingProgress) -> APIRouter:
    router = APIRouter(prefix="/workspaces/{workspace_id}/training-progress", tags=["Interview history"])

    @router.get("", responses=ACCESS_RESPONSES)
    async def get_training_progress(workspace_id: UUID, user: CurrentUser) -> TrainingProgressResponse:
        """Compare the own finished interviews in this workspace topic by topic. Other workspaces never count."""
        return TrainingProgressResponse.from_topics(await get_progress(workspace_id, user.user_id))

    return router
