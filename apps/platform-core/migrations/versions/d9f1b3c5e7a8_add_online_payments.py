"""Add the copies of the online subscriptions, the processed events of the payment provider and the issues to review.

No plan changes: until somebody pays online, every subscription keeps what the platform team gave.

Revision ID: d9f1b3c5e7a8
Revises: f4b6d8a0c2e5
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "d9f1b3c5e7a8"
down_revision: str | None = "f4b6d8a0c2e5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "payment_customers",
        sa.Column("workspace_id", sa.Uuid(), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("customer_id", sa.String(255), nullable=False, unique=True),
        sa.Column("open_checkout_id", sa.String(255), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "paid_subscriptions",
        sa.Column("id", sa.String(255), primary_key=True),
        sa.Column("customer_id", sa.String(255), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("plan", sa.String(16), nullable=False),
        sa.Column("seats", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("paid_period_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("cancels_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_unpaid", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("overdue_since", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("plan IN ('pro', 'team')", name="ck_paid_subscriptions_plan"),
        sa.CheckConstraint(
            "status IN ('pending', 'active', 'past_due', 'ended', 'expired')", name="ck_paid_subscriptions_status"
        ),
        sa.CheckConstraint("seats > 0", name="ck_paid_subscriptions_seats"),
    )
    op.create_index("ix_paid_subscriptions_workspace_id", "paid_subscriptions", ["workspace_id"])
    op.create_table(
        "payment_events",
        sa.Column("id", sa.String(255), primary_key=True),
        sa.Column("type", sa.String(128), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "payment_issues",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("external_id", sa.String(255), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=True),
        sa.Column("details", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolved_by", sa.Uuid(), nullable=True),
        sa.CheckConstraint(
            "kind IN ('subscription_mismatch', 'duplicate_subscription', 'unknown_plan')", name="ck_payment_issues_kind"
        ),
    )
    op.create_index(
        "uq_payment_issues_open",
        "payment_issues",
        ["kind", "external_id"],
        unique=True,
        postgresql_where=sa.text("resolved_at IS NULL"),
    )
    op.create_index("ix_payment_issues_created_at", "payment_issues", ["created_at"])
    op.add_column(
        "subscriptions",
        sa.Column("paid_subscription_id", sa.String(255), sa.ForeignKey("paid_subscriptions.id"), nullable=True),
    )


def downgrade() -> None:
    """The plans stay until their ``period_end``. Core no longer knows who pays, so stop the payments first."""
    op.drop_column("subscriptions", "paid_subscription_id")
    op.drop_table("payment_issues")
    op.drop_table("payment_events")
    op.drop_table("paid_subscriptions")
    op.drop_table("payment_customers")
