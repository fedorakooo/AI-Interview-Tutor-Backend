"""Add the reports of the interviews and the feedback about them.

The scores are apart from the quotes and the texts, because they are kept for different times.

Revision ID: e3a5c7d9f1b4
Revises: d1f3b5c7e9a2
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "e3a5c7d9f1b4"
down_revision: Union[str, None] = "d1f3b5c7e9a2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "assessments",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("session_id", sa.Uuid(), sa.ForeignKey("interview_sessions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("requests", sa.Integer(), nullable=False),
        sa.Column("overall_score", sa.Integer(), nullable=True),
        sa.Column("is_partial", sa.Boolean(), nullable=True),
        sa.Column("template_version", sa.Integer(), nullable=True),
        sa.Column("algorithm_version", sa.String(64), nullable=True),
        sa.Column("failure_code", sa.String(64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("session_id", name="uq_assessments_session_id"),
        sa.CheckConstraint(
            "status IN ('collecting', 'generating', 'ready', 'ready_without_narrative', 'not_assessed', 'failed')",
            name="ck_assessments_status",
        ),
        sa.CheckConstraint(
            "(status IN ('collecting', 'generating')) = (due_at IS NOT NULL)", name="ck_assessments_due_at"
        ),
        sa.CheckConstraint(
            "(status IN ('generating', 'ready', 'ready_without_narrative'))"
            " = (is_partial IS NOT NULL AND template_version IS NOT NULL AND algorithm_version IS NOT NULL)",
            name="ck_assessments_scored",
        ),
        sa.CheckConstraint("(overall_score IS NULL) = (is_partial IS NOT FALSE)", name="ck_assessments_partial"),
        sa.CheckConstraint("overall_score BETWEEN 0 AND 100", name="ck_assessments_overall_score"),
        sa.CheckConstraint("(status = 'failed') = (failure_code IS NOT NULL)", name="ck_assessments_failure_code"),
    )
    op.create_index(
        "ix_assessments_status_due_at",
        "assessments",
        ["status", "due_at"],
        postgresql_where=sa.text("due_at IS NOT NULL"),
    )
    op.create_index("ix_assessments_workspace_id", "assessments", ["workspace_id"])
    op.create_index("ix_assessments_user_id", "assessments", ["user_id"])

    op.create_table(
        "assessment_topics",
        sa.Column("assessment_id", sa.Uuid(), sa.ForeignKey("assessments.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("topic_id", sa.String(64), primary_key=True),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("required", sa.Boolean(), nullable=False),
        sa.Column("weight", sa.Integer(), nullable=False),
        sa.Column("verdict", sa.String(16), nullable=False),
        sa.CheckConstraint(
            "verdict IN ('strong', 'adequate', 'weak', 'not_assessed')", name="ck_assessment_topics_verdict"
        ),
    )

    op.create_table(
        "assessment_details",
        sa.Column("assessment_id", sa.Uuid(), sa.ForeignKey("assessments.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("topics", postgresql.JSONB(), nullable=False),
        sa.Column("prompt_version", sa.String(64), nullable=True),
        sa.Column("model", sa.String(200), nullable=True),
        sa.CheckConstraint("(prompt_version IS NULL) = (model IS NULL)", name="ck_assessment_details_texts"),
    )

    op.create_table(
        "assessment_feedback",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("assessment_id", sa.Uuid(), sa.ForeignKey("assessments.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("comment", sa.Text(), nullable=False),
        sa.Column("transcript_access_granted", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("assessment_id", name="uq_assessment_feedback_assessment_id"),
    )
    op.create_index("ix_assessment_feedback_created_at", "assessment_feedback", ["created_at"])
    op.create_index("ix_assessment_feedback_user_id", "assessment_feedback", ["user_id"])


def downgrade() -> None:
    """Every report and every complaint is lost. The journals stay in Interview Runtime."""
    op.drop_table("assessment_feedback")
    op.drop_table("assessment_details")
    op.drop_table("assessment_topics")
    op.drop_table("assessments")
