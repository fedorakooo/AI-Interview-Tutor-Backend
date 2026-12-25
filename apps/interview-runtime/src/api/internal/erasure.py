from uuid import UUID

from fastapi import APIRouter, Depends

from src.api.dependencies.container import ContainerDep
from src.api.security import require_internal_service
from src.application.dtos.erasure_result import ErasureResult

router = APIRouter(
    prefix="/api/internal/erasure",
    tags=["Internal erasure"],
    dependencies=[Depends(require_internal_service)],
)


@router.post("/{session_id}", response_model=ErasureResult)
async def erase_session_data(session_id: UUID, container: ContainerDep) -> ErasureResult:
    return await container.data_erasure_service.erase(session_id)


@router.post("/{session_id}/cv", response_model=ErasureResult)
async def erase_session_cv(session_id: UUID, container: ContainerDep) -> ErasureResult:
    return await container.data_erasure_service.erase_cv(session_id)
