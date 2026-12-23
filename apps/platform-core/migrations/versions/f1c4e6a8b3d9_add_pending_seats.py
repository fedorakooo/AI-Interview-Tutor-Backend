"""Store the added seats that wait for their payment, and record the seats that could not be restored.

Revision ID: f1c4e6a8b3d9
Revises: e9b3d5f7a2c8
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f1c4e6a8b3d9"
down_revision: str | None = "e9b3d5f7a2c8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NAME = "ck_payment_issues_kind"
KINDS = (
    "'subscription_mismatch', 'duplicate_subscription', 'unknown_plan', 'pack_mismatch', 'pack_refund_shortfall',"
    " 'pack_without_workspace', 'subscription_without_workspace', 'manual_plan_conflict', 'wrong_plan',"
    " 'payment_dispute'"
)


def upgrade() -> None:
    op.add_column("paid_subscriptions", sa.Column("pending_seats", sa.Integer(), nullable=True))
    op.add_column("paid_subscriptions", sa.Column("pending_until", sa.DateTime(timezone=True), nullable=True))
    op.drop_constraint(NAME, "payment_issues")
    op.create_check_constraint(NAME, "payment_issues", f"kind IN ({KINDS}, 'seats_not_restored')")


def downgrade() -> None:
    op.execute("DELETE FROM payment_issues WHERE kind = 'seats_not_restored'")
    op.drop_constraint(NAME, "payment_issues")
    op.create_check_constraint(NAME, "payment_issues", f"kind IN ({KINDS})")
    op.drop_column("paid_subscriptions", "pending_until")
    op.drop_column("paid_subscriptions", "pending_seats")
