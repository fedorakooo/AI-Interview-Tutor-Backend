import sqlalchemy as sa
from alembic import op

revision = "5a0000000002"
down_revision = "5a0000000001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("sample_notes", sa.Column("text", sa.String(), nullable=False))


def downgrade() -> None:
    op.drop_column("sample_notes", "text")
