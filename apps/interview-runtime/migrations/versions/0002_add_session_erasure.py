"""Remember that a session was erased, so that nothing can write to it again.

Revision ID: 0002
Revises: 0001
"""

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | None = None
depends_on: str | None = None

SCHEMA = "interview"


def upgrade() -> None:
    op.add_column("sessions", sa.Column("erased_at", sa.DateTime(timezone=True)), schema=SCHEMA)


def downgrade() -> None:
    op.drop_column("sessions", "erased_at", schema=SCHEMA)
