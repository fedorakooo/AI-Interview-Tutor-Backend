"""Add the periods, the reservations and the ledger of interviews, and the prices of models.

Nothing is filled. A period appears with its first interview and takes its limit from the subscription, which every
workspace already has. So an existing personal workspace on the trial gets its three interviews once, and the months of
an existing paid plan count from the ``period_start`` that step 3.3 stored. The interviews of the hiring flow were never
counted and do not count now. The prices stay empty until somebody adds the real ones.

Revision ID: b8d0f2a4c6e9
Revises: a7c9e1b3d5f8
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "b8d0f2a4c6e9"
down_revision: Union[str, None] = "a7c9e1b3d5f8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# The trigger stops every role, including the owner of the table. The role of the application loses the rights too. It
# does not exist in a test database, which has one role for everything.
PROTECT_LEDGER = (
    """
CREATE FUNCTION refuse_credit_ledger_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'credit_ledger is append-only' USING ERRCODE = 'restrict_violation';
END
$$
""",
    """
CREATE TRIGGER credit_ledger_is_append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON credit_ledger
FOR EACH STATEMENT EXECUTE FUNCTION refuse_credit_ledger_change()
""",
    """
DO $$
BEGIN
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'core_app') THEN
        REVOKE UPDATE, DELETE, TRUNCATE ON credit_ledger FROM core_app;
    END IF;
END
$$
""",
)


def upgrade() -> None:
    op.add_column("subscriptions", sa.Column("end_notice_for", sa.DateTime(timezone=True), nullable=True))

    op.create_table(
        "usage_periods",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False),
        sa.Column("plan", sa.String(16), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("interview_limit", sa.Integer(), nullable=False),
        sa.Column("used", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("reserved", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("notified_percent", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("plan IN ('trial', 'pro', 'team_pilot', 'team')", name="ck_usage_periods_plan"),
        sa.CheckConstraint("ends_at > starts_at", name="ck_usage_periods_dates"),
        sa.CheckConstraint(
            "(plan IN ('trial', 'team_pilot')) = (ends_at IS NULL)", name="ck_usage_periods_one_time_plan"
        ),
        sa.CheckConstraint("interview_limit >= 0 AND used >= 0 AND reserved >= 0", name="ck_usage_periods_counters"),
        sa.CheckConstraint("notified_percent IN (0, 80, 100)", name="ck_usage_periods_notified_percent"),
        sa.UniqueConstraint("workspace_id", "plan", "starts_at", name="uq_usage_periods_start"),
    )
    op.create_index(
        "uq_usage_periods_trial",
        "usage_periods",
        ["workspace_id"],
        unique=True,
        postgresql_where=sa.text("plan = 'trial'"),
    )

    op.create_table(
        "usage_reservations",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("operation_id", sa.Uuid(), nullable=False),
        sa.Column("period_id", sa.Uuid(), sa.ForeignKey("usage_periods.id", ondelete="CASCADE"), nullable=False),
        sa.Column("amount", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(
            "status IN ('reserved', 'settled', 'released', 'refunded')", name="ck_usage_reservations_status"
        ),
        sa.CheckConstraint("amount > 0", name="ck_usage_reservations_amount"),
        sa.UniqueConstraint("operation_id", name="uq_usage_reservations_operation_id"),
    )
    op.create_index("ix_usage_reservations_period_id", "usage_reservations", ["period_id"])

    op.create_table(
        "credit_ledger",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("entry_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("period_id", sa.Uuid(), nullable=True),
        sa.Column("operation_id", sa.Uuid(), nullable=True),
        sa.Column("interviews", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("provider", sa.String(64), nullable=True),
        sa.Column("model", sa.String(128), nullable=True),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column("amount_microdollars", sa.BigInteger(), nullable=True),
        sa.Column("unpriced", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(
            "kind IN ('interview_settled', 'interview_refunded', 'model_usage')", name="ck_credit_ledger_kind"
        ),
        sa.CheckConstraint(
            "CASE kind WHEN 'interview_settled' THEN interviews > 0 WHEN 'interview_refunded' THEN interviews < 0"
            " ELSE interviews = 0 END",
            name="ck_credit_ledger_interviews",
        ),
        sa.CheckConstraint(
            "kind = 'model_usage' OR (period_id IS NOT NULL AND operation_id IS NOT NULL)",
            name="ck_credit_ledger_interview_period",
        ),
        sa.CheckConstraint(
            "(kind = 'model_usage') = (provider IS NOT NULL AND model IS NOT NULL)", name="ck_credit_ledger_model"
        ),
        sa.CheckConstraint("unpriced = (amount_microdollars IS NULL)", name="ck_credit_ledger_unpriced"),
        sa.UniqueConstraint("entry_id", name="uq_credit_ledger_entry_id"),
    )
    op.create_index("ix_credit_ledger_period_id", "credit_ledger", ["period_id"])
    op.create_index("ix_credit_ledger_workspace_id", "credit_ledger", ["workspace_id"])
    for statement in PROTECT_LEDGER:
        op.execute(statement)

    op.create_table(
        "model_prices",
        sa.Column("provider", sa.String(64), primary_key=True),
        sa.Column("model", sa.String(128), primary_key=True),
        sa.Column("effective_from", sa.DateTime(timezone=True), primary_key=True),
        sa.Column("input_price", sa.BigInteger(), nullable=False),
        sa.Column("output_price", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("input_price >= 0 AND output_price >= 0", name="ck_model_prices_values"),
    )


def downgrade() -> None:
    """The plans stay. The usage, the ledger and the prices are lost."""
    op.drop_table("model_prices")
    op.drop_table("credit_ledger")
    op.execute("DROP FUNCTION refuse_credit_ledger_change()")
    op.drop_table("usage_reservations")
    op.drop_table("usage_periods")
    op.drop_column("subscriptions", "end_notice_for")
