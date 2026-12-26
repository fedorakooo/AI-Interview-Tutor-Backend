"""Erase the published CV jobs in the outbox.

The path of the file in a job holds the id of the person, and an older version kept it for 14 days, also after the
deletion of the account. A pending job becomes sensitive, so the dispatcher erases it after the publication.

Revision ID: c1e3a5b7d9f2
Revises: b7d2f4a6c8e1
"""

from collections.abc import Sequence

from alembic import op

revision: str = "c1e3a5b7d9f2"
down_revision: str | None = "b7d2f4a6c8e1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "UPDATE outbox_messages SET is_sensitive = true,"
        " body = CASE WHEN published_at IS NULL THEN body ELSE '{}'::jsonb END,"
        " secret_expires_at = CASE WHEN published_at IS NULL THEN created_at + interval '7 days' END"
        " WHERE message_type = 'CVAnalysisJobMessage'"
    )


def downgrade() -> None:
    """The erased jobs were published, so nobody needs them."""
