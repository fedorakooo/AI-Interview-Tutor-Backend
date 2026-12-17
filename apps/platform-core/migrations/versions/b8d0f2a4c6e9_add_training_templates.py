"""Add training templates and their versions, which never change after the publication.

The system templates are not here: every instance of Core loads them from its files after the start.

Revision ID: b8d0f2a4c6e9
Revises: a7c9e1b3d5f8
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "b8d0f2a4c6e9"
down_revision: Union[str, None] = "a7c9e1b3d5f8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# A deletion stays possible, because the templates of a closed organization are erased with it.
REFUSE_CHANGE = """
CREATE FUNCTION refuse_training_template_version_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'A published version of a training template cannot change' USING ERRCODE = 'restrict_violation';
END
$$
"""
PROTECT_VERSIONS = """
CREATE TRIGGER training_template_versions_immutable BEFORE UPDATE ON training_template_versions
FOR EACH ROW EXECUTE FUNCTION refuse_training_template_version_change()
"""


def upgrade() -> None:
    op.create_table(
        "training_templates",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=True),
        sa.Column("catalogue_key", sa.String(64), nullable=True, unique=True),
        sa.Column("draft", postgresql.JSONB(), nullable=True),
        sa.Column("draft_needs_review", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("latest_version", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("(workspace_id IS NULL) = (catalogue_key IS NOT NULL)", name="ck_training_templates_owner"),
        sa.CheckConstraint("(workspace_id IS NULL) = (created_by IS NULL)", name="ck_training_templates_created_by"),
        sa.CheckConstraint(
            "workspace_id IS NOT NULL OR (draft IS NULL AND archived_at IS NULL)", name="ck_training_templates_system"
        ),
        sa.CheckConstraint("draft IS NOT NULL OR NOT draft_needs_review", name="ck_training_templates_review"),
        sa.CheckConstraint("latest_version >= 0", name="ck_training_templates_latest_version"),
    )
    op.create_index(
        "ix_training_templates_workspace_id_created_at", "training_templates", ["workspace_id", "created_at"]
    )

    op.create_table(
        "training_template_versions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("template_id", sa.Uuid(), sa.ForeignKey("training_templates.id", ondelete="CASCADE"), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("content", postgresql.JSONB(), nullable=False),
        sa.Column("published_by", sa.Uuid(), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("template_id", "number", name="uq_training_template_versions_template_id_number"),
        sa.CheckConstraint("number > 0", name="ck_training_template_versions_number"),
    )
    op.execute(REFUSE_CHANGE)
    op.execute(PROTECT_VERSIONS)


def downgrade() -> None:
    """Every template is lost."""
    op.drop_table("training_template_versions")
    op.execute("DROP FUNCTION refuse_training_template_version_change()")
    op.drop_table("training_templates")
