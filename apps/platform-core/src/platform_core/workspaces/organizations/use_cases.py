from collections.abc import Callable, Sequence
from dataclasses import dataclass, fields
from datetime import UTC, datetime
from uuid import UUID

from platform_core.workspaces.access import require_access
from platform_core.workspaces.entities import (
    Workspace,
    WorkspaceAccess,
    WorkspaceKind,
    WorkspaceRole,
    WorkspaceStatus,
)
from platform_core.workspaces.errors import OrganizationExistsError, PersonalWorkspaceSettingError
from platform_core.workspaces.policies import DEFAULT_RETENTION_DAYS, Permission
from platform_core.workspaces.steps import IWorkspaceStep
from platform_core.workspaces.unit_of_work import WorkspacesUnitOfWork


@dataclass(frozen=True)
class WorkspaceChanges:
    """New settings. ``None`` keeps the stored value."""

    name: str | None = None
    retention_days: int | None = None
    personal_features_enabled: bool | None = None


class ListWorkspaces:
    def __init__(self, unit_of_work: Callable[[], WorkspacesUnitOfWork]) -> None:
        self._unit_of_work = unit_of_work

    async def __call__(self, user_id: UUID) -> list[WorkspaceAccess]:
        async with self._unit_of_work() as uow:
            return await uow.workspaces.find_by_member(user_id)


class GetWorkspace:
    def __init__(self, unit_of_work: Callable[[], WorkspacesUnitOfWork]) -> None:
        self._unit_of_work = unit_of_work

    async def __call__(self, workspace_id: UUID, user_id: UUID) -> WorkspaceAccess:
        async with self._unit_of_work() as uow:
            return await require_access(workspace_id, user_id, Permission.VIEW, uow)


class CreateOrganization:
    """With ``is_single`` the installation has at most one open organization."""

    def __init__(
        self,
        unit_of_work: Callable[[], WorkspacesUnitOfWork],
        steps: Sequence[IWorkspaceStep],
        *,
        is_single: bool = False,
    ) -> None:
        self._unit_of_work = unit_of_work
        self._steps = steps
        self._is_single = is_single

    async def __call__(self, user_id: UUID, name: str) -> WorkspaceAccess:
        workspace = Workspace(
            kind=WorkspaceKind.ORGANIZATION,
            name=name,
            owner_user_id=user_id,
            created_at=datetime.now(UTC),
            retention_days=DEFAULT_RETENTION_DAYS,
        )
        async with self._unit_of_work() as uow:
            if self._is_single and await uow.workspaces.has_open_organization():
                raise OrganizationExistsError()
            await uow.workspaces.add(workspace)
            _record(uow, "workspace.created", workspace.id, user_id)
            for step in self._steps:
                await step.workspace_created(workspace, uow)
        return WorkspaceAccess(workspace, WorkspaceRole.OWNER)


class UpdateWorkspace:
    def __init__(self, unit_of_work: Callable[[], WorkspacesUnitOfWork]) -> None:
        self._unit_of_work = unit_of_work

    async def __call__(self, workspace_id: UUID, user_id: UUID, changes: WorkspaceChanges) -> WorkspaceAccess:
        async with self._unit_of_work() as uow:
            access = await require_access(workspace_id, user_id, Permission.MANAGE_SETTINGS, uow, for_update=True)
            workspace = access.workspace
            given = {item.name: value for item in fields(changes) if (value := getattr(changes, item.name)) is not None}
            if workspace.kind == WorkspaceKind.PERSONAL and given.keys() - {"name"}:
                raise PersonalWorkspaceSettingError()
            if changed := [name for name, value in given.items() if getattr(workspace, name) != value]:
                for name in changed:
                    setattr(workspace, name, given[name])
                await uow.workspaces.save(workspace)
                _record(uow, "workspace.updated", workspace_id, user_id, fields=changed)
            return access


class CloseOrganization:
    """Nobody can open the organization any more. ``ApplyRetention`` erases its data 30 days later."""

    def __init__(self, unit_of_work: Callable[[], WorkspacesUnitOfWork], steps: Sequence[IWorkspaceStep]) -> None:
        self._unit_of_work = unit_of_work
        self._steps = steps

    async def __call__(self, workspace_id: UUID, user_id: UUID) -> None:
        async with self._unit_of_work() as uow:
            access = await require_access(workspace_id, user_id, Permission.OWN_ORGANIZATION, uow, for_update=True)
            access.workspace.status = WorkspaceStatus.CLOSED
            access.workspace.closed_at = datetime.now(UTC)
            await uow.workspaces.save(access.workspace)
            await uow.invitations.revoke_pending(workspace_id)
            _record(uow, "workspace.closed", workspace_id, user_id)
            for step in self._steps:
                await step.workspace_closed(workspace_id, user_id, uow)


def _record(uow: WorkspacesUnitOfWork, action: str, workspace_id: UUID, user_id: UUID, **details: list[str]) -> None:
    uow.audit.record(
        action,
        actor_user_id=user_id,
        target_type="workspace",
        target_id=workspace_id,
        workspace_id=workspace_id,
        details=details,
    )
