import logging
from collections.abc import Callable
from datetime import UTC, datetime

from platform_core.candidate_profile.errors import CvStorageError
from platform_core.candidate_profile.interfaces import ICvStorage
from platform_core.candidate_profile.policies import OBJECT_PREFIX, ORPHAN_AGE
from platform_core.candidate_profile.unit_of_work import CandidateProfileUnitOfWork

logger = logging.getLogger(__name__)

BATCH_SIZE = 20


class DeleteCvFiles:
    """Deletes the files of the deleted CVs. A file is forgotten only after the storage has confirmed its deletion."""

    def __init__(self, unit_of_work: Callable[[], CandidateProfileUnitOfWork], storage: ICvStorage) -> None:
        self._unit_of_work = unit_of_work
        self._storage = storage

    async def __call__(self) -> bool:
        async with self._unit_of_work() as uow:
            keys = await uow.file_deletions.take(BATCH_SIZE)
            for key in keys:
                try:
                    await self._storage.delete(key)
                except CvStorageError as error:
                    logger.warning("CV file was not deleted and waits for another attempt error=%s", error)
                    await uow.file_deletions.postpone(key)
                else:
                    await uow.file_deletions.finish(key)
        return len(keys) == BATCH_SIZE


class DeleteOrphanCvFiles:
    """Deletes the files that no CV refers to, for example after a crash between the upload and the transaction."""

    def __init__(self, unit_of_work: Callable[[], CandidateProfileUnitOfWork], storage: ICvStorage) -> None:
        self._unit_of_work = unit_of_work
        self._storage = storage

    async def __call__(self) -> bool:
        deleted = 0
        async for keys in self._storage.find_old(OBJECT_PREFIX, datetime.now(UTC) - ORPHAN_AGE):
            async with self._unit_of_work() as uow:
                stored = await uow.cvs.find_stored_keys(keys)
            for key in set(keys) - stored:
                await self._storage.delete(key)
                deleted += 1
        if deleted:
            logger.info("CV files without a record deleted count=%s", deleted)
        return False
