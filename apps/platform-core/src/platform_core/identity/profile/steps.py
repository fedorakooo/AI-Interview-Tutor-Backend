from abc import ABC, abstractmethod
from uuid import UUID

from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork


class IAccountDeletionStep(ABC):
    """What another module removes together with an account.

    The step works in the transaction of the deletion, before the row of the user is deleted. If it raises, or if a
    record that must stay still refers to the user, nothing is deleted.
    """

    @abstractmethod
    async def run(self, user_id: UUID, uow: SqlAlchemyUnitOfWork) -> None: ...
