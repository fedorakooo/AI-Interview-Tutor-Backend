"""Add subscriptions and plan requests, and give every workspace the plan of its user or its organization.

``users.subscription_tier`` and ``organizations.plan`` stay as they are. They become a copy that only Core writes until
step 5.12. The statements that fill the table skip the workspaces that already have a subscription.

Revision ID: c5e7a9b1d3f6
Revises: b4d6f8a0c2e4
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "c5e7a9b1d3f6"
down_revision: Union[str, None] = "b4d6f8a0c2e4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# The old columns hold neither the start nor the end of a paid plan. The start is the moment of the migration, and the
# end stays empty: the plan goes on as before until the platform team sets a date.
ADD_PERSONAL_SUBSCRIPTIONS = """
INSERT INTO subscriptions (workspace_id, plan, status, period_start, seats)
SELECT w.id, old.plan, 'active', CASE WHEN old.plan = 'trial' THEN w.created_at ELSE now() END, 1
FROM workspaces w
JOIN users u ON u.id = w.owner_user_id
CROSS JOIN LATERAL (SELECT CASE WHEN u.subscription_tier IN ('pro', 'team') THEN 'pro' ELSE 'trial' END AS plan) old
WHERE w.kind = 'personal'
ON CONFLICT (workspace_id) DO NOTHING
"""
# A paid organization gets as many seats as it already uses, including the invitations that can still be accepted.
ADD_PAID_ORGANIZATIONS = """
INSERT INTO subscriptions (workspace_id, plan, status, period_start, seats, interviews_per_seat)
SELECT w.id, 'team', 'active', now(),
       greatest(1, (SELECT count(*) FROM workspace_members m WHERE m.workspace_id = w.id AND m.status = 'active')
         + (SELECT count(*) FROM workspace_invitations i
            WHERE i.workspace_id = w.id AND i.status = 'pending' AND i.expires_at > now())),
       20
FROM workspaces w
JOIN organizations o ON o.id = w.id AND o.plan IN ('pro', 'team')
WHERE w.kind = 'organization'
ON CONFLICT (workspace_id) DO NOTHING
"""
ADD_OTHER_ORGANIZATIONS = """
INSERT INTO subscriptions (workspace_id, status)
SELECT id, 'inactive' FROM workspaces WHERE kind = 'organization'
ON CONFLICT (workspace_id) DO NOTHING
"""
FILL = (ADD_PERSONAL_SUBSCRIPTIONS, ADD_PAID_ORGANIZATIONS, ADD_OTHER_ORGANIZATIONS)


def upgrade() -> None:
    op.create_table(
        "subscriptions",
        sa.Column("workspace_id", sa.Uuid(), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("plan", sa.String(16), nullable=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("period_start", sa.DateTime(timezone=True), nullable=True),
        sa.Column("period_end", sa.DateTime(timezone=True), nullable=True),
        sa.Column("seats", sa.Integer(), nullable=True),
        sa.Column("interviews_per_seat", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("plan IN ('trial', 'pro', 'team_pilot', 'team')", name="ck_subscriptions_plan"),
        sa.CheckConstraint("status IN ('active', 'inactive')", name="ck_subscriptions_status"),
        sa.CheckConstraint("(status = 'active') = (plan IS NOT NULL)", name="ck_subscriptions_active_plan"),
        sa.CheckConstraint("(plan IS NULL) = (seats IS NULL)", name="ck_subscriptions_plan_seats"),
        sa.CheckConstraint("seats > 0", name="ck_subscriptions_seats"),
        sa.CheckConstraint("(plan IS NULL) = (period_start IS NULL)", name="ck_subscriptions_plan_period"),
        sa.CheckConstraint("period_end > period_start", name="ck_subscriptions_period"),
        sa.CheckConstraint(
            "(plan IS NOT DISTINCT FROM 'team') = (interviews_per_seat IS NOT NULL)",
            name="ck_subscriptions_interviews_per_seat",
        ),
    )
    for statement in FILL:
        op.execute(statement)
    # With the primary key this leaves exactly one subscription for every workspace.
    op.create_foreign_key(
        "fk_workspaces_subscription",
        "workspaces",
        "subscriptions",
        ["id"],
        ["workspace_id"],
        deferrable=True,
        initially="DEFERRED",
    )

    op.create_table(
        "plan_requests",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False),
        sa.Column("requested_plan", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="open"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("resolved_by", sa.Uuid(), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("requested_plan IN ('pro', 'team_pilot', 'team')", name="ck_plan_requests_requested_plan"),
        sa.CheckConstraint("status IN ('open', 'approved', 'cancelled')", name="ck_plan_requests_status"),
        sa.CheckConstraint(
            "(status = 'open') = (resolved_at IS NULL) AND (status = 'open') = (resolved_by IS NULL)",
            name="ck_plan_requests_resolution",
        ),
    )
    op.create_index(
        "uq_plan_requests_open",
        "plan_requests",
        ["workspace_id", "requested_plan"],
        unique=True,
        postgresql_where=sa.text("status = 'open'"),
    )
    op.create_index("ix_plan_requests_workspace_id", "plan_requests", ["workspace_id"])
    op.create_index("ix_plan_requests_status_created_at", "plan_requests", ["status", "created_at"])


def downgrade() -> None:
    """The plans stay in the old columns. Their dates and seats, and the plan requests, are lost."""
    op.drop_table("plan_requests")
    op.drop_constraint("fk_workspaces_subscription", "workspaces")
    op.drop_table("subscriptions")
