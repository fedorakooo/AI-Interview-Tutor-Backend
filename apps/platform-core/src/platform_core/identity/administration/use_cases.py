"""Actions of the platform team. Every change is recorded in the audit in the same transaction."""

from collections.abc import Callable
from dataclasses import fields
from uuid import UUID

from platform_core.identity.entities import ProfileChanges, User, UserFilter
from platform_core.identity.errors import UserNotFoundError
from platform_core.identity.interfaces import IIdentityUnitOfWork

PROFILE_FIELDS = tuple(field.name for field in fields(ProfileChanges))


class GetUser:
    def __init__(self, unit_of_work: Callable[[], IIdentityUnitOfWork]) -> None:
        self._unit_of_work = unit_of_work

    async def __call__(self, user_id: UUID) -> User:
        async with self._unit_of_work() as uow:
            user = await uow.users.get(user_id)
        if user is None:
            raise UserNotFoundError(f"User with ID {user_id} not found")
        return user


class FindUsers:
    def __init__(self, unit_of_work: Callable[[], IIdentityUnitOfWork]) -> None:
        self._unit_of_work = unit_of_work

    async def __call__(self, user_filter: UserFilter) -> tuple[list[User], int]:
        async with self._unit_of_work() as uow:
            return await uow.users.find(user_filter)


class UpdateUser:
    def __init__(self, unit_of_work: Callable[[], IIdentityUnitOfWork]) -> None:
        self._unit_of_work = unit_of_work

    async def __call__(
        self, user_id: UUID, changes: ProfileChanges, is_blocked: bool | None, *, actor_user_id: UUID
    ) -> User:
        async with self._unit_of_work() as uow:
            user = await uow.users.get(user_id, for_update=True)
            if user is None:
                raise UserNotFoundError(f"User with ID {user_id} not found")
            before = {name: getattr(user, name) for name in PROFILE_FIELDS}
            changes.apply(user)
            if changed := [name for name in PROFILE_FIELDS if getattr(user, name) != before[name]]:
                uow.audit.record(
                    "user.updated",
                    actor_user_id=actor_user_id,
                    target_type="user",
                    target_id=user_id,
                    details={"fields": changed},
                )
            if is_blocked is not None and is_blocked != user.is_blocked:
                user.set_blocked(is_blocked)
                uow.audit.record(
                    "user.blocked" if is_blocked else "user.unblocked",
                    actor_user_id=actor_user_id,
                    target_type="user",
                    target_id=user_id,
                )
            return await uow.users.save(user)


class MakeAdministrator:
    """The person who runs the server does it. The audit needs an account as the actor, so it names the new
    administrator, and the details tell the difference."""

    def __init__(self, unit_of_work: Callable[[], IIdentityUnitOfWork]) -> None:
        self._unit_of_work = unit_of_work

    async def __call__(self, username: str) -> bool:
        """Return False when the account is an administrator already."""
        async with self._unit_of_work() as uow:
            found = await uow.users.get_by_username(username)
            user = await uow.users.get(found.id, for_update=True) if found else None
            if user is None:
                raise UserNotFoundError(f"User {username} not found")
            if not user.make_administrator():
                return False
            await uow.users.save(user)
            uow.audit.record(
                "user.made_administrator",
                actor_user_id=user.id,
                target_type="user",
                target_id=user.id,
                details={"source": "server_command"},
            )
        return True
