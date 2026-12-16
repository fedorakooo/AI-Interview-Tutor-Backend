import sqlalchemy as sa
from alembic import op

revision = "5a0000000001"
down_revision = None
branch_labels = ("sample_extension",)
# The revision of Core that this table needs.
depends_on = "6df8a9b0c1d2"


def upgrade() -> None:
    op.create_table("sample_notes", sa.Column("id", sa.Uuid(), primary_key=True))


def downgrade() -> None:
    op.drop_table("sample_notes")
