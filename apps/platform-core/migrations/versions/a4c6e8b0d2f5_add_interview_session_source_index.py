"""Add an index that finds the interview sessions of one source.

Revision ID: a4c6e8b0d2f5
Revises: f3b5d7e9a1c4
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "a4c6e8b0d2f5"
down_revision: Union[str, None] = "f3b5d7e9a1c4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_index(
        "ix_interview_sessions_source",
        "interview_sessions",
        ["source_id", "source_kind"],
        postgresql_where=sa.text("source_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_interview_sessions_source", table_name="interview_sessions")
