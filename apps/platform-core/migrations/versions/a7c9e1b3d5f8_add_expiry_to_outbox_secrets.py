"""Add the moment when the secret of an outbox message stops working.

A message that nobody could publish kept its link with a token forever. A pending message of the old version gets the
longest lifetime of its links, which is one day.

Revision ID: a7c9e1b3d5f8
Revises: e1a3c5d7f9b2
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "a7c9e1b3d5f8"
down_revision: Union[str, None] = "e1a3c5d7f9b2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("outbox_messages", sa.Column("secret_expires_at", sa.DateTime(timezone=True)))
    op.execute(
        "UPDATE outbox_messages SET secret_expires_at = created_at + interval '1 day'"
        " WHERE is_sensitive AND published_at IS NULL"
    )


def downgrade() -> None:
    op.drop_column("outbox_messages", "secret_expires_at")
