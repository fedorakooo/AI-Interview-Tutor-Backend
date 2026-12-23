"""Reads accounts for the other modules in the transaction of the caller."""

from collections.abc import Iterable
from dataclasses import dataclass
from uuid import UUID

from platform_core.identity.entities import User
from platform_core.identity.repository import UserRepository
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork


@dataclass(frozen=True)
class Account:
    """What another module may know about a user."""

    id: UUID
    first_name: str
    second_name: str
    email: str
    is_email_verified: bool
    is_blocked: bool


async def get_account(user_id: UUID, uow: SqlAlchemyUnitOfWork, *, for_update: bool = False) -> Account | None:
    """A caller that also locks a workspace must lock the account first, or it can deadlock with an account deletion."""
    user = await UserRepository(uow.session).get(user_id, for_update=for_update)
    return _to_account(user) if user else None


async def find_account(email: str, uow: SqlAlchemyUnitOfWork) -> Account | None:
    users = UserRepository(uow.session)
    user = await users.get_by_email(email) or await users.get_by_email(email.lower())
    return _to_account(user) if user else None


async def get_accounts(user_ids: Iterable[UUID], uow: SqlAlchemyUnitOfWork) -> dict[UUID, Account]:
    return {user.id: _to_account(user) for user in await UserRepository(uow.session).get_many(user_ids)}


async def hold_accounts(user_ids: Iterable[UUID], uow: SqlAlchemyUnitOfWork) -> set[UUID]:
    """Lock the accounts that new rows will refer to, and return the ids that exist.

    Like ``get_account(..., for_update=True)``, it comes before the lock of a workspace. Several transactions can hold
    an account together.
    """
    return await UserRepository(uow.session).hold_many(user_ids)


async def copy_subscription_tier(user_id: UUID, tier: str, uow: SqlAlchemyUnitOfWork) -> None:
    """TEMP(step-5.12): Billing repeats the plan of the personal workspace for the code that still reads the user."""
    await UserRepository(uow.session).copy_subscription_tier(user_id, tier)


def _to_account(user: User) -> Account:
    return Account(user.id, user.first_name, user.second_name, user.email, user.is_email_verified, user.is_blocked)
