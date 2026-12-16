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


class SetSubscriptionTier:
    """TEMP(step-3.3): the Billing module replaces the tier with a subscription.

    Until then the action is here, because only one component may write the table of users.
    """

    def __init__(self, unit_of_work: Callable[[], IIdentityUnitOfWork]) -> None:
        self._unit_of_work = unit_of_work

    async def __call__(self, user_id: UUID, tier: str, *, actor_user_id: UUID) -> None:
        async with self._unit_of_work() as uow:
            user = await uow.users.get(user_id, for_update=True)
            if user is None:
                raise UserNotFoundError("User not found")
            uow.audit.record(
                "user.tier_changed",
                actor_user_id=actor_user_id,
                target_type="user",
                target_id=user_id,
                details={"from": user.subscription_tier, "to": tier},
            )
            user.subscription_tier = tier
            await uow.users.save(user)
