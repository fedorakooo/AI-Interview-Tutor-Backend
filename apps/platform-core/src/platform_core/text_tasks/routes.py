from uuid import UUID

from fastapi import APIRouter, HTTPException
from shared_models.messaging.text_events import TextTaskInput

from platform_core.platform.http.internal import InternalServiceGuard
from platform_core.text_tasks.interfaces import ITextTaskSource


def create_internal_text_tasks_router(source: ITextTaskSource, guard: InternalServiceGuard) -> APIRouter:
    """For AI Processing Worker only. The gateway does not route /api/internal."""
    router = APIRouter(
        prefix="/api/internal/text-tasks",
        tags=["Internal"],
        dependencies=[guard.dependency],
        responses={401: {"description": "The token of the internal services is missing or wrong"}},
    )

    @router.get("/{task_id}", responses={404: {"description": "Nobody needs this text"}})
    async def get_text_task(task_id: UUID) -> TextTaskInput:
        if (task := await source.get_input(task_id)) is None:
            raise HTTPException(404, "Text task not found")
        return task

    return router
