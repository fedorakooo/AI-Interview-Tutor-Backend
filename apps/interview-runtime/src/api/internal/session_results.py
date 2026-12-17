from uuid import UUID

from fastapi import APIRouter, Depends
from shared_models.assessment import SessionResultView

from src.api.dependencies.container import ContainerDep
from src.api.security import require_internal_service

router = APIRouter(
    prefix="/api/internal/session-results",
    tags=["Internal session results"],
    dependencies=[Depends(require_internal_service)],
)


@router.get("/{session_id}", response_model=SessionResultView)
async def get_session_result(session_id: UUID, container: ContainerDep) -> SessionResultView:
    return await container.session_result_service.get(session_id)
