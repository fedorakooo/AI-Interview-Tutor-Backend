"""Remove the reports, the messages and the journals of the hiring flow.

Its sessions have no workspace. Their data is lost: make a backup and check it before this revision.

Revision ID: 0004
Revises: 0003
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | None = None
depends_on: str | None = None

SCHEMA = "interview"

# An erased session has no workspace either, but it has no journal. Its row stays, so it still refuses late writes.
# It is one statement, because without the journal the old sessions cannot be found any more.
DELETE_OLD_SESSIONS = f"""
WITH old AS (
    SELECT s.session_id FROM {SCHEMA}.sessions s
    WHERE s.workspace_id IS NULL AND EXISTS (SELECT FROM {SCHEMA}.session_events e WHERE e.session_id = s.session_id)
), events AS (
    DELETE FROM {SCHEMA}.session_events WHERE session_id IN (SELECT session_id FROM old)
)
DELETE FROM {SCHEMA}.sessions WHERE session_id IN (SELECT session_id FROM old)
"""


def upgrade() -> None:
    op.execute(DELETE_OLD_SESSIONS)
    op.execute(f"DELETE FROM {SCHEMA}.outbox_messages WHERE message_type = 'AssessmentCompleted'")
    for table in ("feedback", "assessment_reviews", "assessments"):
        op.drop_table(table, schema=SCHEMA)


def downgrade() -> None:
    """The tables come back empty. Only a backup has their data."""
    op.create_table(
        "assessments",
        sa.Column("session_id", sa.Uuid(), primary_key=True),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        schema=SCHEMA,
    )
    op.create_table(
        "assessment_reviews",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("review_id", sa.Uuid(), nullable=False),
        sa.Column("session_id", sa.Uuid(), nullable=False),
        sa.Column("focus_id", sa.String(64), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("review_id", name="uq_assessment_reviews_review_id"),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_assessment_reviews_session_id_created_at",
        "assessment_reviews",
        ["session_id", "created_at"],
        schema=SCHEMA,
    )
    op.create_table(
        "feedback",
        sa.Column("session_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("session_id", "version"),
        schema=SCHEMA,
    )
