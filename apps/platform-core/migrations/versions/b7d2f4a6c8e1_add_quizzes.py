"""Add the quizzes, their questions and answers, and the uses of the quizzes in the periods of a plan.

Revision ID: b7d2f4a6c8e1
Revises: f1c4e6a8b3d9
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

from platform_core.platform.db.workspace_isolation import isolate_by_parent, isolate_by_workspace, remove_isolation

revision: str = "b7d2f4a6c8e1"
down_revision: str | None = "f1c4e6a8b3d9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _time(name: str, *, nullable: bool = False) -> sa.Column[sa.DateTime]:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def upgrade() -> None:
    op.create_table(
        "quizzes",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("topic_title", sa.String(200), nullable=False),
        sa.Column("session_id", sa.Uuid()),
        sa.Column("topic_id", sa.String(64)),
        sa.Column("template_id", sa.Uuid()),
        sa.Column("level", sa.String(16), nullable=False),
        sa.Column("language", sa.String(2), nullable=False),
        sa.Column("question_count", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("failure", sa.String(16)),
        _time("due_at", nullable=True),
        sa.Column("requests", sa.Integer(), nullable=False),
        sa.Column("prompt_version", sa.String(64)),
        sa.Column("model", sa.String(200)),
        sa.Column("idempotency_key", sa.String(255), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        _time("created_at"),
        sa.UniqueConstraint("workspace_id", "user_id", "idempotency_key", name="uq_quizzes_workspace_id_user_id_key"),
        sa.CheckConstraint("status IN ('generating', 'ready', 'failed')", name="ck_quizzes_status"),
        sa.CheckConstraint("(status = 'failed') = (failure IS NOT NULL)", name="ck_quizzes_failure"),
        sa.CheckConstraint("(status = 'generating') = (due_at IS NOT NULL)", name="ck_quizzes_due_at"),
        sa.CheckConstraint("level IN ('junior', 'middle', 'senior')", name="ck_quizzes_level"),
        sa.CheckConstraint("language IN ('en', 'ru')", name="ck_quizzes_language"),
        sa.CheckConstraint("(session_id IS NULL) = (topic_id IS NULL)", name="ck_quizzes_topic"),
    )
    op.create_index("ix_quizzes_user_id", "quizzes", ["user_id"])
    op.create_index("ix_quizzes_due_at", "quizzes", ["due_at"], postgresql_where=sa.text("due_at IS NOT NULL"))
    op.create_table(
        "quiz_questions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("quiz_id", sa.Uuid(), sa.ForeignKey("quizzes.id", ondelete="CASCADE"), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("type", sa.String(32), nullable=False),
        sa.Column("prompt", sa.Text(), nullable=False),
        sa.Column("choices", JSONB(), nullable=False),
        sa.Column("reference_answer", sa.Text()),
        sa.Column("rubric", JSONB(), nullable=False),
        sa.Column("explanation", sa.Text()),
        _time("review_at", nullable=True),
        sa.UniqueConstraint("quiz_id", "position", name="uq_quiz_questions_quiz_id_position"),
        sa.CheckConstraint(
            "type IN ('single_choice', 'multiple_choice', 'open_question', 'flashcard')", name="ck_quiz_questions_type"
        ),
        sa.CheckConstraint("review_at IS NULL OR type = 'flashcard'", name="ck_quiz_questions_review_at"),
    )
    op.create_index(
        "ix_quiz_questions_review_at",
        "quiz_questions",
        ["review_at"],
        postgresql_where=sa.text("review_at IS NOT NULL"),
    )
    op.create_table(
        "quiz_attempts",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("quiz_id", sa.Uuid(), sa.ForeignKey("quizzes.id", ondelete="CASCADE"), nullable=False),
        sa.Column("question_id", sa.Uuid(), sa.ForeignKey("quiz_questions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("choice_ids", JSONB(), nullable=False),
        sa.Column("answer_text", sa.Text()),
        sa.Column("rating", sa.String(8)),
        sa.Column("score", sa.Integer()),
        sa.Column("is_correct", sa.Boolean()),
        sa.Column("covered_points", JSONB(), nullable=False),
        sa.Column("feedback", sa.Text()),
        _time("due_at", nullable=True),
        sa.Column("requests", sa.Integer(), nullable=False),
        sa.Column("idempotency_key", sa.String(255), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        _time("created_at"),
        _time("finished_at", nullable=True),
        sa.UniqueConstraint("question_id", "idempotency_key", name="uq_quiz_attempts_question_id_key"),
        sa.CheckConstraint(
            "status IN ('checking', 'awaiting_rating', 'graded', 'failed')", name="ck_quiz_attempts_status"
        ),
        sa.CheckConstraint(
            "(status = 'graded') = (score IS NOT NULL) AND (status = 'graded') = (is_correct IS NOT NULL)",
            name="ck_quiz_attempts_grade",
        ),
        sa.CheckConstraint("score BETWEEN 0 AND 10", name="ck_quiz_attempts_score"),
        sa.CheckConstraint("rating IN ('again', 'good', 'easy')", name="ck_quiz_attempts_rating"),
        sa.CheckConstraint("(status = 'checking') = (due_at IS NOT NULL)", name="ck_quiz_attempts_due_at"),
    )
    op.create_index("ix_quiz_attempts_quiz_id", "quiz_attempts", ["quiz_id"])
    op.create_index(
        "ix_quiz_attempts_due_at", "quiz_attempts", ["due_at"], postgresql_where=sa.text("due_at IS NOT NULL")
    )
    op.create_table(
        "quiz_uses",
        sa.Column("quiz_id", sa.Uuid(), primary_key=True),
        sa.Column("period_id", sa.Uuid(), sa.ForeignKey("usage_periods.id", ondelete="CASCADE"), nullable=False),
        sa.Column("is_returned", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_quiz_uses_period_id", "quiz_uses", ["period_id"])
    for statement in (
        *isolate_by_workspace("quizzes"),
        *isolate_by_parent("quiz_questions", "quiz_id", "quizzes"),
        *isolate_by_parent("quiz_attempts", "quiz_id", "quizzes"),
    ):
        op.execute(statement)


def downgrade() -> None:
    """The quizzes with their answers and uses are lost."""
    # The policies of the child tables read the quizzes, so all of them go first.
    for table in ("quiz_attempts", "quiz_questions", "quizzes"):
        for statement in remove_isolation(table):
            op.execute(statement)
    for table in ("quiz_uses", "quiz_attempts", "quiz_questions", "quizzes"):
        op.drop_table(table)
