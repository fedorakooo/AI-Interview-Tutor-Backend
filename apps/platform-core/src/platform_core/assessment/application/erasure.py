import logging
from collections.abc import Callable
from typing import Final
from uuid import UUID

from platform_core.assessment.application.interfaces import IAssessmentUnitOfWork
from platform_core.identity.public import IAccountDeletionStep
from platform_core.platform.clock import Clock
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.training.public import take_expired_texts

logger = logging.getLogger(__name__)

BATCH_SIZE: Final = 100


class EraseReportsOfAccount(IAccountDeletionStep):
    """An organization keeps the scores without the person, the texts and the quotes."""

    def __init__(self, join: Callable[[SqlAlchemyUnitOfWork], IAssessmentUnitOfWork], clock: Clock) -> None:
        self._join = join
        self._clock = clock

    async def run(self, user_id: UUID, uow: SqlAlchemyUnitOfWork) -> None:
        await self._join(uow).assessments.erase_person(user_id, self._clock())


class EraseExpiredTexts:
    """A step of a background task. It leaves only the scores of a person who left an organization 30 days ago."""

    def __init__(self, unit_of_work: Callable[[], IAssessmentUnitOfWork], clock: Clock) -> None:
        self._unit_of_work = unit_of_work
        self._clock = clock

    async def __call__(self) -> bool:
        now = self._clock()
        async with self._unit_of_work() as uow:
            session_ids = await take_expired_texts(now, uow, limit=BATCH_SIZE)
            await uow.assessments.erase_texts(session_ids, now)
        if session_ids:
            logger.info("Texts of former members erased count=%s", len(session_ids))
        return len(session_ids) == BATCH_SIZE
