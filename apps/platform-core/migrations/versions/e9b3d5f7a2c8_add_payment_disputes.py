"""Record the disputes of the payments.

Revision ID: e9b3d5f7a2c8
Revises: d7f2b9c4e1a6
"""

from collections.abc import Sequence

from alembic import op

revision: str = "e9b3d5f7a2c8"
down_revision: str | None = "d7f2b9c4e1a6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NAME = "ck_payment_issues_kind"
KINDS = (
    "'subscription_mismatch', 'duplicate_subscription', 'unknown_plan', 'pack_mismatch', 'pack_refund_shortfall',"
    " 'pack_without_workspace', 'subscription_without_workspace', 'manual_plan_conflict', 'wrong_plan'"
)


def upgrade() -> None:
    op.drop_constraint(NAME, "payment_issues")
    op.create_check_constraint(NAME, "payment_issues", f"kind IN ({KINDS}, 'payment_dispute')")


def downgrade() -> None:
    """The recorded disputes are lost. They stay at the provider."""
    op.execute("DELETE FROM payment_issues WHERE kind = 'payment_dispute'")
    op.drop_constraint(NAME, "payment_issues")
    op.create_check_constraint(NAME, "payment_issues", f"kind IN ({KINDS})")
