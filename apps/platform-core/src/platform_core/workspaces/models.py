from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    Computed,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from platform_core.platform.db.base import Base


class WorkspaceORM(Base):
    """The database itself keeps exactly one owner.

    The deferred foreign key needs a member with the role ``owner`` for ``owner_user_id`` at the end of every
    transaction, and the index on the members allows only one. In the same way every workspace needs a subscription,
    which Billing adds in the transaction that creates the workspace.
    """

    __tablename__ = "workspaces"
    __table_args__ = (
        CheckConstraint("kind IN ('personal', 'organization')", name="ck_workspaces_kind"),
        CheckConstraint("status IN ('active', 'closed')", name="ck_workspaces_status"),
        CheckConstraint("(status = 'closed') = (closed_at IS NOT NULL)", name="ck_workspaces_closed_at"),
        CheckConstraint("kind = 'organization' OR status = 'active'", name="ck_workspaces_personal_is_active"),
        CheckConstraint("(kind = 'organization') = (retention_days IS NOT NULL)", name="ck_workspaces_retention_kind"),
        CheckConstraint("retention_days > 0", name="ck_workspaces_retention_days"),
        Index("uq_workspaces_personal_owner", "owner_user_id", unique=True, postgresql_where=text("kind = 'personal'")),
        Index("ix_workspaces_owner_user_id", "owner_user_id"),
        ForeignKeyConstraint(
            ["id", "owner_user_id", "owner_role"],
            ["workspace_members.workspace_id", "workspace_members.user_id", "workspace_members.role"],
            name="fk_workspaces_owner_is_member",
            deferrable=True,
            initially="DEFERRED",
            use_alter=True,
        ),
        ForeignKeyConstraint(
            ["id"],
            ["subscriptions.workspace_id"],
            name="fk_workspaces_subscription",
            deferrable=True,
            initially="DEFERRED",
            use_alter=True,
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(16))
    name: Mapped[str] = mapped_column(String(120))
    owner_user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    owner_role: Mapped[str] = mapped_column(String(16), Computed("'owner'::character varying", persisted=True))
    retention_days: Mapped[int | None]
    personal_features_enabled: Mapped[bool] = mapped_column(server_default=text("false"))
    status: Mapped[str] = mapped_column(String(16), server_default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class WorkspaceMemberORM(Base):
    """A person who left stays as an inactive row, because the results in the workspace still refer to them."""

    __tablename__ = "workspace_members"
    __table_args__ = (
        CheckConstraint("role IN ('owner', 'admin', 'member')", name="ck_workspace_members_role"),
        CheckConstraint("status IN ('active', 'inactive')", name="ck_workspace_members_status"),
        CheckConstraint("(status = 'inactive') = (left_at IS NOT NULL)", name="ck_workspace_members_left_at"),
        CheckConstraint("role <> 'owner' OR status = 'active'", name="ck_workspace_members_owner_is_active"),
        UniqueConstraint("workspace_id", "user_id", "role", name="uq_workspace_members_role"),
        Index("uq_workspace_members_owner", "workspace_id", unique=True, postgresql_where=text("role = 'owner'")),
        Index("ix_workspace_members_user_id", "user_id"),
    )

    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    role: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), server_default="active")
    joined_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    left_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class WorkspaceInvitationORM(Base):
    """The token itself is never stored."""

    __tablename__ = "workspace_invitations"
    __table_args__ = (
        CheckConstraint("role IN ('admin', 'member')", name="ck_workspace_invitations_role"),
        CheckConstraint(
            "status IN ('pending', 'accepted', 'revoked', 'expired')", name="ck_workspace_invitations_status"
        ),
        UniqueConstraint("token_hash", name="uq_workspace_invitations_token_hash"),
        Index(
            "uq_workspace_invitations_pending_email",
            "workspace_id",
            "email",
            unique=True,
            postgresql_where=text("status = 'pending'"),
        ),
        Index("ix_workspace_invitations_workspace_id", "workspace_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    email: Mapped[str] = mapped_column(String(320))
    role: Mapped[str] = mapped_column(String(16))
    token_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), server_default="pending")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
