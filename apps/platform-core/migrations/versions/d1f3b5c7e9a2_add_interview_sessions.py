"""Add interview sessions with the context that Interview Runtime receives.

Revision ID: d1f3b5c7e9a2
Revises: c9e1a3b5d7f0
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "d1f3b5c7e9a2"
down_revision: Union[str, None] = "c9e1a3b5d7f0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "interview_sessions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=True),
        sa.Column(
            "template_version_id",
            sa.Uuid(),
            sa.ForeignKey("training_template_versions.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("source_kind", sa.String(64), nullable=True),
        sa.Column("source_id", sa.Uuid(), nullable=True),
        sa.Column("context", postgresql.JSONB(), nullable=True),
        sa.Column("idempotency_key", sa.String(255), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("start_deadline", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint(
            "workspace_id", "user_id", "idempotency_key", name="uq_interview_sessions_workspace_id_user_id_key"
        ),
        sa.CheckConstraint(
            "status IN ('created', 'in_progress', 'completed', 'abandoned', 'failed', 'expired')",
            name="ck_interview_sessions_status",
        ),
        sa.CheckConstraint("(source_kind IS NULL) = (source_id IS NULL)", name="ck_interview_sessions_source"),
        sa.CheckConstraint("user_id IS NOT NULL OR context IS NULL", name="ck_interview_sessions_erased"),
    )
    op.create_index(
        "uq_interview_sessions_active",
        "interview_sessions",
        ["workspace_id", "user_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('created', 'in_progress')"),
    )
    op.create_index(
        "ix_interview_sessions_start_deadline",
        "interview_sessions",
        ["start_deadline"],
        postgresql_where=sa.text("status = 'created'"),
    )
    op.create_index("ix_interview_sessions_user_id", "interview_sessions", ["user_id"])
    op.create_index("ix_interview_sessions_template_version_id", "interview_sessions", ["template_version_id"])


def downgrade() -> None:
    """Every session is lost. The used interviews stay in the records of Billing."""
    op.drop_table("interview_sessions")
