from collections.abc import Collection, Iterable
from datetime import UTC, datetime
from uuid import UUID

from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.platform.db.workspace_isolation import enter_workspace
from platform_core.workspaces.entities import MemberStatus, Workspace, WorkspaceAccess, WorkspaceRole, WorkspaceStatus
from platform_core.workspaces.errors import WorkspaceAccessDeniedError, WorkspaceNotFoundError
from platform_core.workspaces.policies import Permission, is_allowed
from platform_core.workspaces.repository import WorkspaceRepository


async def require_access(
    workspace_id: UUID,
    user_id: UUID,
    permission: Permission,
    uow: SqlAlchemyUnitOfWork,
    *,
    for_update: bool = False,
) -> WorkspaceAccess:
    """The only access check for the data of a workspace. It reads the database, so a lost right acts at once.

    It also opens the protected rows of this workspace to the transaction. Without it the database shows none.

    ``for_update`` locks the workspace until the end of the transaction. Every change of the members, the invitations
    and the seats takes this lock, so the changes run one after another and each one checks the current state.
    """
    workspace = await get_open_workspace(workspace_id, uow, for_update=for_update)
    member = await WorkspaceRepository(uow.session).get_member(workspace_id, user_id)
    if member is None or member.status != MemberStatus.ACTIVE:
        raise WorkspaceNotFoundError()
    if not is_allowed(workspace.kind, member.role, permission):
        raise WorkspaceAccessDeniedError()
    await enter_workspace(workspace_id, uow.session)
    return WorkspaceAccess(workspace, member.role)


async def get_open_workspace(workspace_id: UUID, uow: SqlAlchemyUnitOfWork, *, for_update: bool = False) -> Workspace:
    """Checks no membership, so it is only for the platform team, whose right comes from the role of the account."""
    workspace = await WorkspaceRepository(uow.session).get(workspace_id, for_update=for_update)
    if workspace is None or workspace.status != WorkspaceStatus.ACTIVE:
        raise WorkspaceNotFoundError()
    return workspace


async def hold_open_workspace(workspace_id: UUID, uow: SqlAlchemyUnitOfWork) -> Workspace:
    """Keep the members, the seats and the plan as they are until the end of the transaction.

    Unlike ``for_update``, several transactions can hold a workspace together. It checks no membership. A caller that
    also needs ``for_update`` must take it before this, or two such callers can deadlock.
    """
    workspace = await WorkspaceRepository(uow.session).hold(workspace_id)
    if workspace is None or workspace.status != WorkspaceStatus.ACTIVE:
        raise WorkspaceNotFoundError()
    return workspace


async def get_workspaces(workspace_ids: Iterable[UUID], uow: SqlAlchemyUnitOfWork) -> dict[UUID, Workspace]:
    """Return the closed ones too. Like ``get_open_workspace``, it is only for the platform team."""
    return {item.id: item for item in await WorkspaceRepository(uow.session).get_many(workspace_ids)}


async def get_personal_workspace(user_id: UUID, uow: SqlAlchemyUnitOfWork) -> Workspace:
    """Like ``require_access``, it opens the protected rows of the workspace, because the person owns it."""
    workspace = await WorkspaceRepository(uow.session).get_personal(user_id)
    if workspace is None:
        raise WorkspaceNotFoundError()
    await enter_workspace(workspace.id, uow.session)
    return workspace


async def get_active_member_ids(
    workspace_id: UUID, uow: SqlAlchemyUnitOfWork, roles: Collection[WorkspaceRole] = tuple(WorkspaceRole)
) -> list[UUID]:
    """Checks no access, so it is only for a consequence of an event, such as a notification."""
    members = await WorkspaceRepository(uow.session).get_active_members(workspace_id)
    return [item.user_id for item in members if item.role in roles]


async def count_seats(workspace_id: UUID, uow: SqlAlchemyUnitOfWork) -> int:
    """Count the taken seats: every active member and every invitation that can still be accepted."""
    return await WorkspaceRepository(uow.session).count_seats(workspace_id, datetime.now(UTC))
