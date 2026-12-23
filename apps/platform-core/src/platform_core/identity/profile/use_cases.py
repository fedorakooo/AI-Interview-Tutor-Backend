from collections.abc import Callable
from uuid import UUID

from jwt_handler.exceptions import InvalidTokenError

from platform_core.identity.entities import ProfileChanges, User
from platform_core.identity.interfaces import IIdentityUnitOfWork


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
