"""Mark the outbox messages whose body must not stay in the database after the publication.

Revision ID: 8fa0c1d2e3f4
Revises: 7e09b0c1d2e3
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "8fa0c1d2e3f4"
down_revision: Union[str, None] = "7e09b0c1d2e3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "outbox_messages", sa.Column("is_sensitive", sa.Boolean(), nullable=False, server_default=sa.text("false"))
    )


def downgrade() -> None:
    op.drop_column("outbox_messages", "is_sensitive")
