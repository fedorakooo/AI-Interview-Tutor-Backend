"""The deletion of an account. It is a process, because the storage and Interview Runtime can be out of reach.

One transaction closes the access: it deletes the user with everything in the database, notes what has to disappear
elsewhere, and starts the process. The background tasks of the modules erase the rest until it is confirmed.
"""

import logging
from collections.abc import Callable, Sequence
from datetime import timedelta
from typing import Final
from uuid import UUID, uuid4

from platform_core.identity.entities import AccountDeletion, DeletionReason
from platform_core.identity.errors import UserDeletionConflictError, UserNotFoundError
from platform_core.identity.profile.steps import IAccountDeletionStep
from platform_core.identity.unit_of_work import IdentityUnitOfWork
from platform_core.platform.clock import Clock

logger = logging.getLogger(__name__)

BATCH_SIZE: Final = 100
# The storage and Runtime usually answer in seconds, so a longer erasure needs a look.
EXPECTED_DURATION: Final = timedelta(days=1)


class DeleteAccount:
    """Deletes the account. The steps delete what the other modules keep about it.

    ``unit_of_work`` sees the rows of all workspaces, because the person can have data in several.
    """

    def __init__(
        self, unit_of_work: Callable[[], IdentityUnitOfWork], steps: Sequence[IAccountDeletionStep], clock: Clock
    ) -> None:
        self._unit_of_work = unit_of_work
        self._steps = steps
        self._clock = clock

    async def __call__(self, user_id: UUID) -> None:
        async with self._unit_of_work() as uow:
            # The lock comes before the locks of the steps, so a parallel change of the memberships waits here.
            if await uow.users.get(user_id, for_update=True) is None:
                raise UserNotFoundError(f"User with ID {user_id} not found")
            if not await self.is_allowed(user_id, uow):
                raise UserDeletionConflictError()
            await self.delete(user_id, DeletionReason.REQUESTED, uow)

    async def is_allowed(self, user_id: UUID, uow: IdentityUnitOfWork) -> bool:
        for step in self._steps:
            if not await step.is_allowed(user_id, uow):
                return False
        return True

    async def delete(self, user_id: UUID, reason: DeletionReason, uow: IdentityUnitOfWork) -> None:
        """The caller has locked the account and checked ``is_allowed``. Raises UserDeletionConflictError."""
        for step in self._steps:
            await step.run(user_id, uow)
        await uow.users.delete(user_id)
        await uow.deletions.add(AccountDeletion(id=uuid4(), user_id=user_id, reason=reason, requested_at=self._clock()))
        logger.info("Account deleted user_id=%s reason=%s", user_id, reason)


class FinishAccountDeletions:
    """A step of a background task. It ends a deletion when nothing of the account is left outside the database."""

    def __init__(
        self, unit_of_work: Callable[[], IdentityUnitOfWork], steps: Sequence[IAccountDeletionStep], clock: Clock
    ) -> None:
        self._unit_of_work = unit_of_work
        self._steps = steps
        self._clock = clock

    async def __call__(self) -> bool:
        async with self._unit_of_work() as uow:
            deletions = await uow.deletions.find_unfinished(BATCH_SIZE)
            for deletion in deletions:
                await self._finish(deletion, uow)
        return False

    async def _finish(self, deletion: AccountDeletion, uow: IdentityUnitOfWork) -> None:
        now = self._clock()
        for step in self._steps:
            if not await step.is_finished(deletion.user_id, uow):
                if deletion.requested_at < now - EXPECTED_DURATION:
                    logger.error(
                        "Account deletion is stuck deletion_id=%s step=%s requested_at=%s",
                        deletion.id,
                        type(step).__name__,
                        deletion.requested_at,
                    )
                return
        await uow.deletions.complete(deletion.id, now)
        logger.info("Account deletion completed deletion_id=%s", deletion.id)
