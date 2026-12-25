from collections.abc import Callable
from datetime import datetime
from uuid import UUID

from platform_core.billing.public import IQuizUsage
from platform_core.identity.public import IAccountDeletionStep
from platform_core.platform.clock import Clock
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.quizzes.interfaces import IQuizzesUnitOfWork
from platform_core.workspaces.public import FORMER_MEMBER_TEXTS_LIFETIME, IRetentionStep, find_former_members


class DeleteQuizzesOfAccount(IAccountDeletionStep):
    """An organization keeps nothing: a quiz is no result of an interview. Runs before the workspace is deleted.

    A quiz in work returns its use to the organization, because its result will find nothing.
    """

    def __init__(self, join: Callable[[SqlAlchemyUnitOfWork], IQuizzesUnitOfWork], usage: IQuizUsage) -> None:
        self._join = join
        self._usage = usage

    async def run(self, user_id: UUID, uow: SqlAlchemyUnitOfWork) -> None:
        for quiz_id in await self._join(uow).quizzes.delete_of_person(user_id):
            await self._usage.give_back(quiz_id, uow)

    async def is_finished(self, user_id: UUID, uow: SqlAlchemyUnitOfWork) -> bool:
        return True


class DeleteOldQuizzes(IRetentionStep):
    """The quizzes of a person who left wait 30 days for a return, like the texts of the reports."""

    def __init__(self, join: Callable[[SqlAlchemyUnitOfWork], IQuizzesUnitOfWork], clock: Clock) -> None:
        self._join = join
        self._clock = clock

    async def delete_expired(self, workspace_id: UUID, before: datetime, uow: SqlAlchemyUnitOfWork) -> None:
        quizzes = self._join(uow).quizzes
        await quizzes.delete_from_workspace(workspace_id, before=before)
        left = await find_former_members(workspace_id, self._clock() - FORMER_MEMBER_TEXTS_LIFETIME, uow)
        if left:
            await quizzes.delete_from_workspace(workspace_id, user_ids=left)

    async def erase_workspace(self, workspace_id: UUID, uow: SqlAlchemyUnitOfWork) -> None:
        await self._join(uow).quizzes.delete_from_workspace(workspace_id)
