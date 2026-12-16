from abc import ABC, abstractmethod
from collections.abc import Sequence
from uuid import UUID

from platform_core.identity.entities import NewUser, User
from platform_core.identity.unit_of_work import IdentityUnitOfWork
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork


class IRegistrationStep(ABC):
    """What another module adds to every new account, for example a personal workspace.

    The step works in the transaction of the registration: if it raises, the account is not created. The container
    passes the steps to Identity, because Identity must not depend on the other modules.
    """

    @abstractmethod
    async def run(self, user_id: UUID, uow: SqlAlchemyUnitOfWork) -> None: ...


async def create_user(uow: IdentityUnitOfWork, new_user: NewUser, steps: Sequence[IRegistrationStep]) -> User:
    """The only way to add an account."""
    user = await uow.users.add(new_user)
    for step in steps:
        await step.run(user.id, uow)
    return user
