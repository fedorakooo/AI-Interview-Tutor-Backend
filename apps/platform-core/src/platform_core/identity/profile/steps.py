from abc import ABC, abstractmethod
from uuid import UUID

from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork


class IAccountDeletionStep(ABC):
    """What another module removes together with an account.

    The step works in the transaction of the deletion, before the row of the user is deleted. If it raises, or if a
    record that must stay still refers to the user, nothing is deleted. The transaction sees the rows of all
    workspaces. What lies outside the database is noted there and erased later, see ``is_finished``.
    """

    async def is_allowed(self, user_id: UUID, uow: SqlAlchemyUnitOfWork) -> bool:
        """Return False while the account must stay, for example because it owns an organization."""
        return True

    @abstractmethod
    async def run(self, user_id: UUID, uow: SqlAlchemyUnitOfWork) -> None: ...

    async def is_finished(self, user_id: UUID, uow: SqlAlchemyUnitOfWork) -> bool:
        """Tell whether the files and the other services have confirmed the erasure. Asked until all steps agree."""
        return True
