from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, StringConstraints

from platform_core.workspaces.entities import WorkspaceAccess, WorkspaceKind, WorkspaceRole

WorkspaceName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=120)]
# The owner gets the role only at the creation of an organization or through a transfer.
AssignableRole = Literal[WorkspaceRole.ADMIN, WorkspaceRole.MEMBER]

ACCESS_RESPONSES: dict[int | str, dict[str, Any]] = {
    403: {"description": "The role in the workspace does not allow this"},
    404: {"description": "Not found, or the workspace belongs to other people"},
}


class WorkspaceResponse(BaseModel):
    id: UUID
    kind: WorkspaceKind
    name: str
    role: WorkspaceRole
    owner_user_id: UUID
    retention_days: int | None
    personal_features_enabled: bool
    created_at: datetime

    @classmethod
    def from_access(cls, access: WorkspaceAccess) -> "WorkspaceResponse":
        """``role`` is the role of the person who asks."""
        workspace = access.workspace
        return cls(
            id=workspace.id,
            kind=workspace.kind,
            name=workspace.name,
            role=access.role,
            owner_user_id=workspace.owner_user_id,
            retention_days=workspace.retention_days,
            personal_features_enabled=workspace.personal_features_enabled,
            created_at=workspace.created_at,
        )
