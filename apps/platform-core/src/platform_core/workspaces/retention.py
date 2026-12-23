"""How long the data of the organizations lives. Personal data stays until its owner deletes it."""

import logging
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta
from uuid import UUID

from shared_models.messaging.delayed_retry import describe_error
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from platform_core.platform.background import BackgroundTask
from platform_core.platform.clock import Clock, utc_now
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.workspaces.entities import Workspace
from platform_core.workspaces.policies import CLOSED_ORGANIZATION_LIFETIME
from platform_core.workspaces.repository import WorkspaceRepository
from platform_core.workspaces.steps import IRetentionStep
from platform_core.workspaces.unit_of_work import WorkspacesUnitOfWork

logger = logging.getLogger(__name__)


class ApplyRetention:
    """A step of a background task. Every organization has its own transaction, so one failure stops no other.

    The steps of the extensions come first, because their rows can refer to the rows of Core.
    """

    def __init__(
        self, unit_of_work: Callable[[], WorkspacesUnitOfWork], steps: Sequence[IRetentionStep], clock: Clock
    ) -> None:
        self._unit_of_work = unit_of_work
        self._steps = steps
        self._clock = clock

    async def __call__(self) -> bool:
        async with self._unit_of_work() as uow:
            workspace_ids = await uow.workspaces.find_organization_ids()
        for workspace_id in workspace_ids:
            try:
                await self._apply(workspace_id)
            except Exception as error:
                logger.error("Retention failed workspace_id=%s error=%s", workspace_id, describe_error(error))
        return False

    async def _apply(self, workspace_id: UUID) -> None:
        now = self._clock()
        async with self._unit_of_work() as uow:
            workspace = await uow.workspaces.get(workspace_id)
            if workspace is None or workspace.retention_days is None:
                return
            if workspace.closed_at is None or workspace.closed_at > now - CLOSED_ORGANIZATION_LIFETIME:
                before = now - timedelta(days=workspace.retention_days)
                for step in self._steps:
                    await step.delete_expired(workspace_id, before, uow)
                return
            await self._erase(workspace, uow)
        logger.info("Closed organization erased workspace_id=%s", workspace_id)

    async def _erase(self, workspace: Workspace, uow: WorkspacesUnitOfWork) -> None:
        await uow.workspaces.get(workspace.id, for_update=True)
        for step in self._steps:
            await step.erase_workspace(workspace.id, uow)
        await uow.workspaces.delete(workspace.id)
        if not await uow.legacy_copy.delete(workspace.id):
            logger.warning("Hiring flow still uses the closed organization workspace_id=%s", workspace.id)
        uow.audit.record(
            "workspace.erased",
            actor_user_id=workspace.owner_user_id,
            target_type="workspace",
            target_id=workspace.id,
            workspace_id=workspace.id,
        )


async def find_former_members(workspace_id: UUID, left_before: datetime, uow: SqlAlchemyUnitOfWork) -> list[UUID]:
    """Return the people who left before this moment and have not come back. For the steps of the retention."""
    return await WorkspaceRepository(uow.session).find_former_members(workspace_id, left_before)


def create_retention_tasks(
    service_session_factory: async_sessionmaker[AsyncSession], steps: Sequence[IRetentionStep], clock: Clock = utc_now
) -> Sequence[BackgroundTask]:
    def unit_of_work() -> WorkspacesUnitOfWork:
        return WorkspacesUnitOfWork(service_session_factory)

    return (BackgroundTask("data retention", ApplyRetention(unit_of_work, steps, clock), interval_seconds=3600),)
