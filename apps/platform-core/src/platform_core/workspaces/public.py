"""What the other modules may use from Workspaces."""

from platform_core.workspaces.access import count_seats, require_access
from platform_core.workspaces.entities import (
    Invitation,
    Workspace,
    WorkspaceAccess,
    WorkspaceKind,
    WorkspaceRole,
)
from platform_core.workspaces.errors import WorkspaceAccessDeniedError, WorkspaceNotFoundError
from platform_core.workspaces.policies import Permission
from platform_core.workspaces.steps import IInvitationSender, IWorkspaceStep

__all__ = [
    "IInvitationSender",
    "IWorkspaceStep",
    "Invitation",
    "Permission",
    "Workspace",
    "WorkspaceAccess",
    "WorkspaceAccessDeniedError",
    "WorkspaceKind",
    "WorkspaceNotFoundError",
    "WorkspaceRole",
    "count_seats",
    "require_access",
]
