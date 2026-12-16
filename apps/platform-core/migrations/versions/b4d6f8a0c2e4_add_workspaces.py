"""Add workspaces and fill them from the users and the organizations.

Every user gets a personal workspace, and an organization becomes a workspace with the same id. The old tables stay as
a copy for the hiring flow until step 5.12. The statements that fill the tables skip the rows that already exist.

Revision ID: b4d6f8a0c2e4
Revises: a1c2e3f4a5b6
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "b4d6f8a0c2e4"
down_revision: Union[str, None] = "a1c2e3f4a5b6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

ADD_PERSONAL_WORKSPACES = """
INSERT INTO workspaces (id, kind, name, owner_user_id, personal_features_enabled, created_at)
SELECT gen_random_uuid(), 'personal', 'Personal', id, true, created_at AT TIME ZONE 'UTC' FROM users
ON CONFLICT (owner_user_id) WHERE kind = 'personal' DO NOTHING
"""
# The old service never left an organization without an active member. Only Core does it, when it closes one, so this
# state after a downgrade means that the organization must stay closed.
ADD_ORGANIZATIONS = """
INSERT INTO workspaces (id, kind, name, owner_user_id, retention_days, status, created_at, updated_at, closed_at)
SELECT o.id, 'organization', o.name, o.owner_user_id, o.retention_days,
       CASE WHEN m.is_closed THEN 'closed' ELSE 'active' END,
       o.created_at, o.updated_at, CASE WHEN m.is_closed THEN m.last_change END
FROM organizations o
CROSS JOIN LATERAL (
    SELECT coalesce(bool_and(status = 'inactive'), false) AS is_closed, max(updated_at) AS last_change
    FROM organization_members WHERE organization_id = o.id
) m
ON CONFLICT (id) DO NOTHING
"""
ADD_OWNERS = """
INSERT INTO workspace_members (workspace_id, user_id, role, joined_at)
SELECT id, owner_user_id, 'owner', created_at FROM workspaces
ON CONFLICT (workspace_id, user_id) DO NOTHING
"""
# A recruiter and a hiring manager become ordinary members.
ADD_MEMBERS = """
INSERT INTO workspace_members (workspace_id, user_id, role, status, joined_at, left_at)
SELECT organization_id, user_id, CASE WHEN role = 'admin' THEN 'admin' ELSE 'member' END, status, created_at,
       CASE WHEN status = 'inactive' THEN updated_at END
FROM organization_members
ON CONFLICT (workspace_id, user_id) DO NOTHING
"""
# The old service let another admin demote or switch off the owner.
REPAIR_OWNERS_IN_THE_COPY = """
INSERT INTO organization_members AS target (organization_id, user_id, role, status)
SELECT id, owner_user_id, 'admin', 'active' FROM workspaces WHERE kind = 'organization' AND status = 'active'
ON CONFLICT (organization_id, user_id) DO UPDATE SET role = 'admin', status = 'active', updated_at = now()
WHERE (target.role, target.status) IS DISTINCT FROM ('admin', 'active')
"""
FILL = (ADD_PERSONAL_WORKSPACES, ADD_ORGANIZATIONS, ADD_OWNERS, ADD_MEMBERS, REPAIR_OWNERS_IN_THE_COPY)


def upgrade() -> None:
    op.create_table(
        "workspaces",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("owner_user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column(
            "owner_role", sa.String(16), sa.Computed("'owner'::character varying", persisted=True), nullable=False
        ),
        sa.Column("retention_days", sa.Integer(), nullable=True),
        sa.Column("personal_features_enabled", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("status", sa.String(16), nullable=False, server_default="active"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("kind IN ('personal', 'organization')", name="ck_workspaces_kind"),
        sa.CheckConstraint("status IN ('active', 'closed')", name="ck_workspaces_status"),
        sa.CheckConstraint("(status = 'closed') = (closed_at IS NOT NULL)", name="ck_workspaces_closed_at"),
        sa.CheckConstraint("kind = 'organization' OR status = 'active'", name="ck_workspaces_personal_is_active"),
        sa.CheckConstraint(
            "(kind = 'organization') = (retention_days IS NOT NULL)", name="ck_workspaces_retention_kind"
        ),
        sa.CheckConstraint("retention_days > 0", name="ck_workspaces_retention_days"),
    )
    op.create_index(
        "uq_workspaces_personal_owner",
        "workspaces",
        ["owner_user_id"],
        unique=True,
        postgresql_where=sa.text("kind = 'personal'"),
    )
    op.create_index("ix_workspaces_owner_user_id", "workspaces", ["owner_user_id"])

    op.create_table(
        "workspace_members",
        sa.Column("workspace_id", sa.Uuid(), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="active"),
        sa.Column("joined_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("left_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("role IN ('owner', 'admin', 'member')", name="ck_workspace_members_role"),
        sa.CheckConstraint("status IN ('active', 'inactive')", name="ck_workspace_members_status"),
        sa.CheckConstraint("(status = 'inactive') = (left_at IS NOT NULL)", name="ck_workspace_members_left_at"),
        sa.CheckConstraint("role <> 'owner' OR status = 'active'", name="ck_workspace_members_owner_is_active"),
        sa.UniqueConstraint("workspace_id", "user_id", "role", name="uq_workspace_members_role"),
    )
    op.create_index(
        "uq_workspace_members_owner",
        "workspace_members",
        ["workspace_id"],
        unique=True,
        postgresql_where=sa.text("role = 'owner'"),
    )
    op.create_index("ix_workspace_members_user_id", "workspace_members", ["user_id"])
    op.create_foreign_key(
        "fk_workspaces_owner_is_member",
        "workspaces",
        "workspace_members",
        ["id", "owner_user_id", "owner_role"],
        ["workspace_id", "user_id", "role"],
        deferrable=True,
        initially="DEFERRED",
    )

    op.create_table(
        "workspace_invitations",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False),
        sa.Column("email", sa.String(320), nullable=False),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("role IN ('admin', 'member')", name="ck_workspace_invitations_role"),
        sa.CheckConstraint(
            "status IN ('pending', 'accepted', 'revoked', 'expired')", name="ck_workspace_invitations_status"
        ),
        sa.UniqueConstraint("token_hash", name="uq_workspace_invitations_token_hash"),
    )
    op.create_index(
        "uq_workspace_invitations_pending_email",
        "workspace_invitations",
        ["workspace_id", "email"],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
    )
    op.create_index("ix_workspace_invitations_workspace_id", "workspace_invitations", ["workspace_id"])

    for statement in FILL:
        op.execute(statement)
    # A later migration of the same run cannot alter a table that still waits for a deferred check.
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    op.execute("SET CONSTRAINTS ALL DEFERRED")


def downgrade() -> None:
    """The organizations and their members stay in the old tables. The invitations are lost."""
    op.drop_table("workspace_invitations")
    op.drop_constraint("fk_workspaces_owner_is_member", "workspaces")
    op.drop_table("workspace_members")
    op.drop_table("workspaces")
