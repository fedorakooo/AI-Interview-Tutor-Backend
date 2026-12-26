from collections.abc import Callable
from datetime import datetime
from uuid import UUID

from platform_core.knowledge.interfaces import IKnowledgeUnitOfWork
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.workspaces.public import IRetentionStep


class DeleteEmptyProfiles(IRetentionStep):
    """The skills disappear with the old interviews, and an empty profile would still name a person who left.

    It runs after the step that deletes the interviews.
    """

    def __init__(self, join: Callable[[SqlAlchemyUnitOfWork], IKnowledgeUnitOfWork]) -> None:
        self._join = join

    async def delete_expired(self, workspace_id: UUID, before: datetime, uow: SqlAlchemyUnitOfWork) -> None:
        await self._join(uow).profiles.delete_empty(workspace_id)

    async def erase_workspace(self, workspace_id: UUID, uow: SqlAlchemyUnitOfWork) -> None:
        """The profiles go with the workspace."""
