from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from uuid import UUID, uuid4


class WorkspaceKind(StrEnum):
    PERSONAL = "personal"
    ORGANIZATION = "organization"


class WorkspaceStatus(StrEnum):
    ACTIVE = "active"
    CLOSED = "closed"


class WorkspaceRole(StrEnum):
    OWNER = "owner"
    ADMIN = "admin"
    MEMBER = "member"


class MemberStatus(StrEnum):
    ACTIVE = "active"
    INACTIVE = "inactive"


class InvitationStatus(StrEnum):
    PENDING = "pending"
    ACCEPTED = "accepted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class Workspace:
    """``retention_days`` belongs to organizations: personal data stays until its owner deletes it."""

    kind: WorkspaceKind
    name: str
    owner_user_id: UUID
    created_at: datetime
    retention_days: int | None = None
    personal_features_enabled: bool = False
    status: WorkspaceStatus = WorkspaceStatus.ACTIVE
    closed_at: datetime | None = None
    id: UUID = field(default_factory=uuid4)


@dataclass
class Member:
    workspace_id: UUID
    user_id: UUID
    role: WorkspaceRole
    joined_at: datetime
    status: MemberStatus = MemberStatus.ACTIVE
    left_at: datetime | None = None


@dataclass
class Invitation:
    workspace_id: UUID
    email: str
    role: WorkspaceRole
    token_hash: str = field(repr=False)
    created_at: datetime
    expires_at: datetime
    status: InvitationStatus = InvitationStatus.PENDING
    id: UUID = field(default_factory=uuid4)


@dataclass(frozen=True)
class WorkspaceAccess:
    """A workspace together with the role of the person who uses it."""

    workspace: Workspace
    role: WorkspaceRole
