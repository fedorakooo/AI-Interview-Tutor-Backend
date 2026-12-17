from collections.abc import Callable
from uuid import UUID

from platform_core.assessment.application.interfaces import IAssessmentUnitOfWork
from platform_core.identity.public import IAccountDeletionStep
from platform_core.platform.clock import Clock
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork


class EraseReportsOfAccount(IAccountDeletionStep):
    """An organization keeps the scores without the person, the texts and the quotes."""

    def __init__(self, join: Callable[[SqlAlchemyUnitOfWork], IAssessmentUnitOfWork], clock: Clock) -> None:
        self._join = join
        self._clock = clock

    async def run(self, user_id: UUID, uow: SqlAlchemyUnitOfWork) -> None:
        await self._join(uow).assessments.erase_person(user_id, self._clock())
