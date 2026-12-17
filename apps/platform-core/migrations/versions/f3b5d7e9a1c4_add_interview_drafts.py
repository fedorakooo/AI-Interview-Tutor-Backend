"""Add interview drafts from a pasted text and the attempts that limit them.

Revision ID: f3b5d7e9a1c4
Revises: e3a5c7d9f1b4
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "f3b5d7e9a1c4"
down_revision: Union[str, None] = "e3a5c7d9f1b4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "interview_drafts",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("content", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_interview_drafts_expires_at", "interview_drafts", ["expires_at"])
    op.create_table(
        "training_draft_attempts",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("attempted_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_training_draft_attempts_user_id_attempted_at", "training_draft_attempts", ["user_id", "attempted_at"]
    )


def downgrade() -> None:
    """The drafts are lost. The sessions that started from them keep their own copy of the template."""
    op.drop_table("training_draft_attempts")
    op.drop_table("interview_drafts")
