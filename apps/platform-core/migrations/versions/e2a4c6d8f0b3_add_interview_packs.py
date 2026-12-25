"""Add the interview packs that a workspace buys in addition to its plan.

A reservation and an entry of the ledger that name a pack do not count in the period that they also name.

Revision ID: e2a4c6d8f0b3
Revises: d9f1b3c5e7a8
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e2a4c6d8f0b3"
down_revision: str | None = "d9f1b3c5e7a8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

KIND = "ck_payment_issues_kind"
KINDS = "'subscription_mismatch', 'duplicate_subscription', 'unknown_plan'"
PACK_KINDS = "'pack_mismatch', 'pack_refund_shortfall', 'pack_without_workspace'"

# Without the packs their interviews belong to the periods again. The limits grow by the same number, so nobody loses
# the rest of a period, and the counters still match the reservations and the ledger.
RETURN_TO_PERIODS = """
UPDATE usage_periods SET
    used = usage_periods.used + packs.used,
    reserved = usage_periods.reserved + packs.reserved,
    interview_limit = usage_periods.interview_limit + packs.used + packs.reserved
FROM (
    SELECT period_id,
        coalesce(sum(amount) FILTER (WHERE status = 'settled'), 0) AS used,
        coalesce(sum(amount) FILTER (WHERE status = 'reserved'), 0) AS reserved
    FROM usage_reservations WHERE pack_id IS NOT NULL GROUP BY period_id
) AS packs
WHERE packs.period_id = usage_periods.id
"""


def upgrade() -> None:
    op.create_table(
        "interview_packs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False),
        sa.Column("payment_id", sa.String(255), nullable=False, unique=True),
        sa.Column("interviews", sa.Integer(), nullable=False),
        sa.Column("refunded", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("used", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("reserved", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("purchased_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("interviews > 0 AND used >= 0 AND reserved >= 0", name="ck_interview_packs_counters"),
        sa.CheckConstraint("refunded BETWEEN 0 AND interviews", name="ck_interview_packs_refunded"),
        sa.CheckConstraint("expires_at > purchased_at", name="ck_interview_packs_dates"),
    )
    op.create_index("ix_interview_packs_workspace_id_expires_at", "interview_packs", ["workspace_id", "expires_at"])
    op.add_column(
        "usage_reservations",
        sa.Column("pack_id", sa.Uuid(), sa.ForeignKey("interview_packs.id", ondelete="CASCADE"), nullable=True),
    )
    op.create_index("ix_usage_reservations_pack_id", "usage_reservations", ["pack_id"])
    op.add_column("credit_ledger", sa.Column("pack_id", sa.Uuid(), nullable=True))
    op.create_index("ix_credit_ledger_pack_id", "credit_ledger", ["pack_id"])
    op.drop_constraint(KIND, "payment_issues")
    op.create_check_constraint(KIND, "payment_issues", f"kind IN ({KINDS}, {PACK_KINDS})")


def downgrade() -> None:
    """The unused interviews of the packs are lost, and so are the issues about the packs."""
    op.execute(RETURN_TO_PERIODS)
    op.execute(f"DELETE FROM payment_issues WHERE kind IN ({PACK_KINDS})")
    op.drop_constraint(KIND, "payment_issues")
    op.create_check_constraint(KIND, "payment_issues", f"kind IN ({KINDS})")
    op.drop_column("credit_ledger", "pack_id")
    op.drop_column("usage_reservations", "pack_id")
    op.drop_table("interview_packs")
