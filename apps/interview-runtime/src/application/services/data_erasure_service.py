from uuid import UUID

from src.application.dtos.erasure_result import ErasureResult
from src.application.interfaces.data_erasure_service import IDataErasureService
from src.domain.interfaces.repositories.session_data_repository import ISessionDataRepository
from src.domain.interfaces.session.session_lock import ISessionLock


class DataErasureService(IDataErasureService):
    def __init__(self, lock: ISessionLock, session_data_repository: ISessionDataRepository) -> None:
        self._lock = lock
        self._session_data_repository = session_data_repository

    async def erase(self, session_id: UUID) -> ErasureResult:
        async with self._lock.hold(session_id):
            deleted = await self._session_data_repository.erase(session_id)
        return ErasureResult(session_id=session_id, deleted=deleted)

    async def erase_cv(self, session_id: UUID) -> ErasureResult:
        async with self._lock.hold(session_id):
            deleted = await self._session_data_repository.erase_cv(session_id)
        return ErasureResult(session_id=session_id, deleted={"cvs": deleted})
