from collections.abc import Callable, Sequence
from uuid import UUID, uuid4

from jwt_handler.exceptions import InvalidTokenError
from shared_models.messaging.user_deleted import UserDeletedMessage

from platform_core.identity.entities import ProfileChanges, User
from platform_core.identity.errors import UserNotFoundError
from platform_core.identity.interfaces import IIdentityUnitOfWork
from platform_core.identity.profile.steps import IAccountDeletionStep
from platform_core.identity.unit_of_work import IdentityUnitOfWork


class GetProfile:
    def __init__(self, unit_of_work: Callable[[], IIdentityUnitOfWork]) -> None:
        self._unit_of_work = unit_of_work

    async def __call__(self, user_id: UUID) -> User:
        async with self._unit_of_work() as uow:
            user = await uow.users.get(user_id)
        if user is None:
            raise InvalidTokenError()
        return user


class UpdateProfile:
    def __init__(self, unit_of_work: Callable[[], IIdentityUnitOfWork]) -> None:
        self._unit_of_work = unit_of_work

    async def __call__(self, user_id: UUID, changes: ProfileChanges) -> User:
        async with self._unit_of_work() as uow:
            user = await uow.users.get(user_id, for_update=True)
            if user is None:
                raise InvalidTokenError()
            changes.apply(user)
            return await uow.users.save(user)


class DeleteAccount:
    """Deletes the account. The service that stores the CV files gets a task to delete them."""

    def __init__(
        self,
        unit_of_work: Callable[[], IdentityUnitOfWork],
        user_deleted_queue: str,
        steps: Sequence[IAccountDeletionStep] = (),
    ) -> None:
        self._unit_of_work = unit_of_work
        self._user_deleted_queue = user_deleted_queue
        self._steps = steps

    async def __call__(self, user_id: UUID) -> None:
        async with self._unit_of_work() as uow:
            # The lock comes before the locks of the steps, so a parallel change of the memberships waits here.
            if await uow.users.get(user_id, for_update=True) is None:
                raise UserNotFoundError(f"User with ID {user_id} not found")
            for step in self._steps:
                await step.run(user_id, uow)
            await uow.users.delete(user_id)
            await uow.outbox.add_task(self._user_deleted_queue, UserDeletedMessage(user_id=user_id), uuid4())
