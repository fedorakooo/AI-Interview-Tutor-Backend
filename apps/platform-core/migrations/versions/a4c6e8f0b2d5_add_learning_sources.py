"""Add the catalogue of the learning sources and what connects it with the weak topics.

Revision ID: a4c6e8f0b2d5
Revises: f3b5d7e9a1c4
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "a4c6e8f0b2d5"
down_revision: Union[str, None] = "f3b5d7e9a1c4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

LEVELS = "level IN ('junior', 'middle', 'senior')"
LANGUAGES = "language IN ('en', 'ru')"
FORMATS = "('book', 'article', 'documentation')"


def upgrade() -> None:
    op.create_table(
        "sources",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("url", sa.String(2000), nullable=False),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("format", sa.String(16), nullable=False),
        sa.Column("level", sa.String(16), nullable=False),
        sa.Column("language", sa.String(2), nullable=False),
        sa.Column("catalogue_version", sa.Integer(), nullable=False),
        sa.Column("next_check_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("failing_since", sa.DateTime(timezone=True), nullable=True),
        sa.Column("failures", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("hidden_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("url", name="uq_sources_url"),
        sa.CheckConstraint(f"format IN {FORMATS}", name="ck_sources_format"),
        sa.CheckConstraint(LEVELS, name="ck_sources_level"),
        sa.CheckConstraint(LANGUAGES, name="ck_sources_language"),
        sa.CheckConstraint("(failures = 0) = (failing_since IS NULL)", name="ck_sources_failures"),
    )
    op.create_index(
        "ix_sources_next_check_at", "sources", ["next_check_at"], postgresql_where=sa.text("hidden_at IS NULL")
    )
    op.create_table(
        "source_topics",
        sa.Column("source_id", sa.Uuid(), sa.ForeignKey("sources.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("topic_key", sa.String(130), primary_key=True),
    )
    op.create_index("ix_source_topics_topic_key", "source_topics", ["topic_key"])
    op.create_table(
        "source_preferences",
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("preferred_format", sa.String(16), nullable=False),
        sa.CheckConstraint(f"preferred_format IN {FORMATS}", name="ck_source_preferences_format"),
    )
    op.create_table(
        "source_matches",
        sa.Column("topic_key", sa.String(130), primary_key=True),
        sa.Column("level", sa.String(16), primary_key=True),
        sa.Column("language", sa.String(2), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=True),
        sa.Column("matched_key", sa.String(130), nullable=True),
        sa.Column("offer", sa.String(64), nullable=False),
        sa.Column("matched_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(LEVELS, name="ck_source_matches_level"),
        sa.CheckConstraint(LANGUAGES, name="ck_source_matches_language"),
    )
    op.create_index("ix_source_matches_workspace_id", "source_matches", ["workspace_id"])
    op.create_table(
        "source_match_requests",
        sa.Column(
            "session_id", sa.Uuid(), sa.ForeignKey("interview_sessions.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_source_match_requests_due_at", "source_match_requests", ["due_at"])
    op.create_table(
        "source_demand",
        sa.Column("topic_key", sa.String(130), primary_key=True),
        sa.Column("level", sa.String(16), primary_key=True),
        sa.Column("language", sa.String(2), primary_key=True),
        sa.Column("reports", sa.Integer(), nullable=False),
        sa.Column("last_reported_on", sa.Date(), nullable=False),
        sa.CheckConstraint(LEVELS, name="ck_source_demand_level"),
        sa.CheckConstraint(LANGUAGES, name="ck_source_demand_language"),
    )


def downgrade() -> None:
    """The preferences and the counted demand are lost. The catalogue comes back from its file."""
    op.drop_table("source_demand")
    op.drop_table("source_match_requests")
    op.drop_table("source_matches")
    op.drop_table("source_preferences")
    op.drop_table("source_topics")
    op.drop_table("sources")
