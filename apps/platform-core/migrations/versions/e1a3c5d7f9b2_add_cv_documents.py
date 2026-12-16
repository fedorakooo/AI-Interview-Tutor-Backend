"""Add CV documents, consents and the results of the hiring CVs, and take over the CVs of the users.

The analyzed data of the old CVs was in MongoDB, and this migration does not read it. A CV that was analyzed there goes
back to ``pending`` and is due at once, so Core sends its file to the worker again. ``user_cv_uploads`` stays until
step 5.12, but nothing writes it any more.

Revision ID: e1a3c5d7f9b2
Revises: c5e7a9b1d3f6
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "e1a3c5d7f9b2"
down_revision: Union[str, None] = "c5e7a9b1d3f6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

COPY_USER_CVS = """
INSERT INTO cv_documents (id, workspace_id, user_id, correlation_id, object_key, original_filename, status, error_code,
                          analysis_requested_at, created_at, updated_at)
SELECT u.id, w.id, u.user_id, u.correlation_id, u.s3_object_key, u.original_filename,
       CASE WHEN u.status = 'failed' THEN 'failed' ELSE 'pending' END,
       CASE WHEN u.status = 'failed' THEN coalesce(u.error_code, 'CV_ANALYSIS_ERROR') END,
       now() - interval '1 hour', u.created_at, u.updated_at
FROM user_cv_uploads u
JOIN workspaces w ON w.owner_user_id = u.user_id AND w.kind = 'personal'
"""


def timestamps() -> tuple[sa.Column, sa.Column]:
    return (
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )


def upgrade() -> None:
    op.create_table(
        "consents",
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("kind", sa.String(32), primary_key=True),
        sa.Column("document_version", sa.String(32), primary_key=True),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )

    op.create_table(
        "cv_documents",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), sa.ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("correlation_id", sa.Uuid(), nullable=False, unique=True),
        sa.Column("object_key", sa.String(512), nullable=False, unique=True),
        sa.Column("original_filename", sa.String(255), nullable=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("error_code", sa.String(64), nullable=True),
        sa.Column("data", postgresql.JSONB(), nullable=True),
        sa.Column("schema_version", sa.Integer(), nullable=True),
        sa.Column("analysis_requested_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("analysis_repeats", sa.Integer(), nullable=False, server_default=sa.text("0")),
        *timestamps(),
        sa.CheckConstraint("status IN ('pending', 'completed', 'failed')", name="ck_cv_documents_status"),
        sa.CheckConstraint("(status = 'completed') = (data IS NOT NULL)", name="ck_cv_documents_data"),
        sa.CheckConstraint("(data IS NULL) = (schema_version IS NULL)", name="ck_cv_documents_schema_version"),
        sa.CheckConstraint("(status = 'failed') = (error_code IS NOT NULL)", name="ck_cv_documents_error_code"),
    )
    op.create_index("ix_cv_documents_workspace_id_user_id", "cv_documents", ["workspace_id", "user_id"])
    op.create_index("ix_cv_documents_user_id", "cv_documents", ["user_id"])
    op.create_index(
        "ix_cv_documents_pending",
        "cv_documents",
        ["analysis_requested_at"],
        postgresql_where=sa.text("status = 'pending'"),
    )
    op.execute(COPY_USER_CVS)

    op.create_table(
        "cv_file_deletions",
        sa.Column("object_key", sa.String(512), primary_key=True),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_cv_file_deletions_next_attempt_at", "cv_file_deletions", ["next_attempt_at"])

    op.create_table(
        "legacy_cv_results",
        sa.Column("correlation_id", sa.Uuid(), primary_key=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("error_code", sa.String(64), nullable=True),
        sa.Column("data", postgresql.JSONB(), nullable=True),
        sa.Column("schema_version", sa.Integer(), nullable=True),
        *timestamps(),
        sa.CheckConstraint("status IN ('completed', 'failed', 'erased')", name="ck_legacy_cv_results_status"),
        sa.CheckConstraint("(status = 'completed') = (data IS NOT NULL)", name="ck_legacy_cv_results_data"),
    )


def downgrade() -> None:
    """The analyzed data and the consents are lost. CVs uploaded after the upgrade are unknown to the old service."""
    op.drop_table("legacy_cv_results")
    op.drop_table("cv_file_deletions")
    op.drop_table("cv_documents")
    op.drop_table("consents")
