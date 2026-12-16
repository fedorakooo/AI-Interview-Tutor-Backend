from datetime import UTC, datetime
from uuid import UUID

from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.workspaces.entities import MemberStatus, WorkspaceAccess, WorkspaceStatus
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

    ``for_update`` locks the workspace until the end of the transaction. Every change of the members, the invitations
    and the seats takes this lock, so the changes run one after another and each one checks the current state.
    """
    workspaces = WorkspaceRepository(uow.session)
    workspace = await workspaces.get(workspace_id, for_update=for_update)
    if workspace is None or workspace.status != WorkspaceStatus.ACTIVE:
        raise WorkspaceNotFoundError()
    member = await workspaces.get_member(workspace_id, user_id)
    if member is None or member.status != MemberStatus.ACTIVE:
        raise WorkspaceNotFoundError()
    if not is_allowed(workspace.kind, member.role, permission):
        raise WorkspaceAccessDeniedError()
    return WorkspaceAccess(workspace, member.role)


async def count_seats(workspace_id: UUID, uow: SqlAlchemyUnitOfWork) -> int:
    """Count the taken seats: every active member and every invitation that can still be accepted."""
    return await WorkspaceRepository(uow.session).count_seats(workspace_id, datetime.now(UTC))
