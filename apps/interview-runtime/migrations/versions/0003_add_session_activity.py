"""Keep the progress of a session in its row, so that an inactive one is found without its journal.

Revision ID: 0003
Revises: 0002
"""

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | None = None
depends_on: str | None = None

SCHEMA = "interview"


def upgrade() -> None:
    op.add_column("sessions", sa.Column("first_answer_at", sa.DateTime(timezone=True)), schema=SCHEMA)
    op.add_column("sessions", sa.Column("finished_at", sa.DateTime(timezone=True)), schema=SCHEMA)
    op.add_column(
        "sessions",
        sa.Column("reply_failures", sa.Integer(), nullable=False, server_default=sa.text("0")),
        schema=SCHEMA,
    )
    op.add_column("sessions", sa.Column("failing_since", sa.DateTime(timezone=True)), schema=SCHEMA)
    op.create_index(
        "ix_sessions_open_updated_at",
        "sessions",
        ["updated_at"],
        schema=SCHEMA,
        postgresql_where=sa.text("first_answer_at IS NOT NULL AND finished_at IS NULL AND workspace_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_sessions_open_updated_at", table_name="sessions", schema=SCHEMA)
    for column in ("failing_since", "reply_failures", "finished_at", "first_answer_at"):
        op.drop_column("sessions", column, schema=SCHEMA)
