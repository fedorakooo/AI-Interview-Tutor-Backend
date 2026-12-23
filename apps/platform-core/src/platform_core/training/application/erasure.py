"""How the interviews of a person or a workspace disappear from Core and from Interview Runtime.

Core deletes its rows and notes the sessions in one transaction. A background task then asks Runtime until it confirms,
so an outage of Runtime delays the erasure and never loses it.
"""

import logging
from collections.abc import Callable
from uuid import UUID

from platform_core.identity.public import IAccountDeletionStep
from platform_core.platform.clock import Clock
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.training.application.interfaces import IRuntimeData, ITrainingUnitOfWork, RuntimeErasureError

logger = logging.getLogger(__name__)

type JoinTraining = Callable[[SqlAlchemyUnitOfWork], ITrainingUnitOfWork]


class EraseRuntimeData:
    """A step of a background task. The next attempt is planned before the request, and no transaction is open in it."""

    def __init__(self, unit_of_work: Callable[[], ITrainingUnitOfWork], runtime: IRuntimeData, clock: Clock) -> None:
        self._unit_of_work = unit_of_work
        self._runtime = runtime
        self._clock = clock

    async def __call__(self) -> bool:
        async with self._unit_of_work() as uow:
            erasure = await uow.runtime_erasures.take(self._clock())
        if erasure is None:
            return False
        try:
            await self._runtime.erase(erasure.session_id, only_cv=erasure.only_cv)
        except RuntimeErasureError as error:
            logger.warning(
                "Interview data is not erased yet session_id=%s attempts=%s reason=%s",
                erasure.session_id,
                erasure.attempts,
                error,
            )
            return True
        async with self._unit_of_work() as uow:
            await uow.runtime_erasures.finish(erasure)
        return True


class EraseSessionsOfAccount(IAccountDeletionStep):
    """An organization keeps the fact of the interview, without the person and the copy of the CV.

    It runs after the memberships have ended, because the workspaces are locked before the sessions, and before the
    personal workspace is deleted, because its sessions disappear together with it.
    """

    def __init__(self, join: JoinTraining, clock: Clock) -> None:
        self._join = join
        self._clock = clock

    async def run(self, user_id: UUID, uow: SqlAlchemyUnitOfWork) -> None:
        training, now = self._join(uow), self._clock()
        await training.runtime_erasures.add(await training.sessions.erase_person(user_id, now), now, user_id=user_id)

    async def is_finished(self, user_id: UUID, uow: SqlAlchemyUnitOfWork) -> bool:
        return not await self._join(uow).runtime_erasures.has_any(user_id)
