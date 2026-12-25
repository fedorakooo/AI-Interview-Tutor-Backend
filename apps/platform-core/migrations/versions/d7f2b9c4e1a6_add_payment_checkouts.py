"""Remember every open payment page, also after its workspace is deleted, and add three kinds of payment issues.

Revision ID: d7f2b9c4e1a6
Revises: e2a4c6d8f0b3
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d7f2b9c4e1a6"
down_revision: str | None = "e2a4c6d8f0b3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

KIND = "ck_payment_issues_kind"
KINDS = (
    "'subscription_mismatch', 'duplicate_subscription', 'unknown_plan', 'pack_mismatch', 'pack_refund_shortfall',"
    " 'pack_without_workspace'"
)
NEW_KINDS = "'subscription_without_workspace', 'manual_plan_conflict', 'wrong_plan'"


def upgrade() -> None:
    op.create_table(
        "payment_checkouts",
        sa.Column("id", sa.String(255), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("kind IN ('plan', 'pack')", name="ck_payment_checkouts_kind"),
    )
    op.create_index("ix_payment_checkouts_workspace_id", "payment_checkouts", ["workspace_id"])
    op.execute(
        "INSERT INTO payment_checkouts (id, workspace_id, kind) SELECT open_checkout_id, workspace_id, 'plan'"
        " FROM payment_customers WHERE open_checkout_id IS NOT NULL"
    )
    op.drop_column("payment_customers", "open_checkout_id")
    op.drop_constraint(KIND, "payment_issues")
    op.create_check_constraint(KIND, "payment_issues", f"kind IN ({KINDS}, {NEW_KINDS})")


def downgrade() -> None:
    """The issues of the new kinds are lost, and so are the open pages of the packs and of the deleted workspaces."""
    op.execute(f"DELETE FROM payment_issues WHERE kind IN ({NEW_KINDS})")
    op.drop_constraint(KIND, "payment_issues")
    op.create_check_constraint(KIND, "payment_issues", f"kind IN ({KINDS})")
    op.add_column("payment_customers", sa.Column("open_checkout_id", sa.String(255), nullable=True))
    op.execute(
        "UPDATE payment_customers SET open_checkout_id = payment_checkouts.id FROM payment_checkouts"
        " WHERE payment_checkouts.workspace_id = payment_customers.workspace_id AND payment_checkouts.kind = 'plan'"
    )
    op.drop_table("payment_checkouts")
