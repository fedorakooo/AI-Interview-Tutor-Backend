"""Keep with an adaptive interview why its topics were chosen.

Revision ID: f4b6d8a0c2e5
Revises: d2f4a6c8e0b3
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "f4b6d8a0c2e5"
down_revision: Union[str, None] = "d2f4a6c8e0b3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("interview_drafts", sa.Column("topic_reasons", postgresql.JSONB(), nullable=True))
    op.add_column("interview_sessions", sa.Column("topic_reasons", postgresql.JSONB(), nullable=True))
    op.create_check_constraint(
        "ck_interview_sessions_reasons_erased", "interview_sessions", "user_id IS NOT NULL OR topic_reasons IS NULL"
    )


def downgrade() -> None:
    """The reasons are lost, and the adaptive interviews stay as usual ones."""
    op.drop_constraint("ck_interview_sessions_reasons_erased", "interview_sessions")
    op.drop_column("interview_sessions", "topic_reasons")
    op.drop_column("interview_drafts", "topic_reasons")
