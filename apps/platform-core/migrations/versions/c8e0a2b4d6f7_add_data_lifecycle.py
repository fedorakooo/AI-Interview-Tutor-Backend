"""Protect the data of the workspaces by row and add what the deletion, the retention and the export need.

The role core_service must exist before this revision, see infra/postgres/add-core-service-role.sh.

Revision ID: c8e0a2b4d6f7
Revises: a4c6e8f0b2d5
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from platform_core.platform.db.workspace_isolation import isolate_by_parent, isolate_by_workspace, remove_isolation

revision: str = "c8e0a2b4d6f7"
down_revision: Union[str, None] = "a4c6e8f0b2d5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

WORKSPACE_TABLES = ("cv_documents", "interview_sessions", "interview_drafts", "assessments")
REPORT_TABLES = ("assessment_topics", "assessment_details", "assessment_feedback")

# A database without the roles of the applications belongs to a test. With them, a missing role would only show up as
# background work that finds nothing.
REQUIRE_ROLE = """
DO $$ BEGIN
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'core_app')
        AND NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'core_service') THEN
        RAISE EXCEPTION 'Create the role core_service first: infra/postgres/add-core-service-role.sh';
    END IF;
END $$
"""
# The migrator owns the schema, so it needs no superuser for this. The ledger is append-only for every application.
GRANT = """
DO $$ BEGIN
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'core_service') THEN
        GRANT USAGE ON SCHEMA public TO core_service;
        GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO core_service;
        GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO core_service;
        ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO core_service;
        ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO core_service;
        REVOKE UPDATE, DELETE, TRUNCATE ON credit_ledger FROM core_service;
    END IF;
END $$
"""
REVOKE = """
DO $$ BEGIN
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'core_service') THEN
        ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON SEQUENCES FROM core_service;
        ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON TABLES FROM core_service;
        REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM core_service;
        REVOKE ALL ON ALL TABLES IN SCHEMA public FROM core_service;
        REVOKE ALL ON SCHEMA public FROM core_service;
    END IF;
END $$
"""

# The people who left before this revision get the same terms as those who leave after it.
ERASE_FORMER_CVS_IN_RUNTIME = """
INSERT INTO runtime_erasures (session_id, user_id, only_cv)
SELECT session.id, session.user_id, true
FROM interview_sessions session
JOIN workspace_members member ON member.workspace_id = session.workspace_id AND member.user_id = session.user_id
WHERE member.status = 'inactive' AND jsonb_typeof(session.context -> 'cv') = 'object'
"""
# An empty CV and not NULL: the context of a template that requires a CV is invalid without one.
LIMIT_FORMER_TEXTS = """
UPDATE interview_sessions session
SET texts_expire_at = member.left_at + interval '30 days',
    context = CASE
        WHEN jsonb_typeof(session.context -> 'cv') = 'object' THEN jsonb_set(
            session.context, '{cv}', '{"specialization": null, "skills": [], "experience": []}'
        )
        ELSE session.context
    END
FROM workspace_members member
WHERE member.workspace_id = session.workspace_id AND member.user_id = session.user_id AND member.status = 'inactive'
"""
# Until now a deleted account left its interviews in Interview Runtime.
ERASE_FORMER_ACCOUNTS_IN_RUNTIME = """
INSERT INTO runtime_erasures (session_id) SELECT id FROM interview_sessions WHERE user_id IS NULL
"""


def upgrade() -> None:
    op.execute(REQUIRE_ROLE)

    # The migration date is the first known activity of every existing account.
    op.add_column(
        "users",
        sa.Column("last_active_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.add_column("users", sa.Column("inactivity_notice_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_users_last_active_at", "users", ["last_active_at"])

    op.create_table(
        "account_deletions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("reason", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("user_id", name="uq_account_deletions_user_id"),
        sa.CheckConstraint("reason IN ('requested', 'inactive')", name="ck_account_deletions_reason"),
        sa.CheckConstraint("status IN ('erasing', 'completed')", name="ck_account_deletions_status"),
        sa.CheckConstraint(
            "(status = 'completed') = (completed_at IS NOT NULL)", name="ck_account_deletions_completed_at"
        ),
    )
    op.create_index(
        "ix_account_deletions_erasing",
        "account_deletions",
        ["requested_at"],
        postgresql_where=sa.text("status = 'erasing'"),
    )

    op.add_column("interview_sessions", sa.Column("texts_expire_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("interview_sessions", sa.Column("texts_erased_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index(
        "ix_interview_sessions_texts_expire_at",
        "interview_sessions",
        ["texts_expire_at"],
        postgresql_where=sa.text("texts_expire_at IS NOT NULL"),
    )
    op.create_table(
        "runtime_erasures",
        sa.Column("session_id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("only_cv", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("requested_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_runtime_erasures_next_attempt_at", "runtime_erasures", ["next_attempt_at"])
    op.create_index("ix_runtime_erasures_user_id", "runtime_erasures", ["user_id"])
    op.execute(ERASE_FORMER_CVS_IN_RUNTIME)
    op.execute(LIMIT_FORMER_TEXTS)
    op.execute(ERASE_FORMER_ACCOUNTS_IN_RUNTIME)

    op.create_table(
        "data_exports",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("object_key", sa.String(512), nullable=False),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("token_hash", sa.String(64), nullable=True),
        sa.Column("link_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("user_id", name="uq_data_exports_user_id"),
        sa.UniqueConstraint("token_hash", name="uq_data_exports_token_hash"),
        sa.CheckConstraint("status IN ('pending', 'ready', 'failed')", name="ck_data_exports_status"),
        sa.CheckConstraint("(status = 'pending') = (next_attempt_at IS NOT NULL)", name="ck_data_exports_next_attempt"),
        sa.CheckConstraint("(status = 'pending') = (expires_at IS NULL)", name="ck_data_exports_expires_at"),
        sa.CheckConstraint("(token_hash IS NULL) = (link_expires_at IS NULL)", name="ck_data_exports_link"),
    )

    for table in WORKSPACE_TABLES:
        for statement in isolate_by_workspace(table):
            op.execute(statement)
    for table in REPORT_TABLES:
        for statement in isolate_by_parent(table, "assessment_id", "assessments"):
            op.execute(statement)
    op.execute(GRANT)


def downgrade() -> None:
    """The erased data does not come back, and the erasures that still wait are lost."""
    op.execute(REVOKE)
    for table in (*REPORT_TABLES, *WORKSPACE_TABLES):
        for statement in remove_isolation(table):
            op.execute(statement)
    op.drop_table("data_exports")
    op.drop_table("runtime_erasures")
    op.drop_index("ix_interview_sessions_texts_expire_at", table_name="interview_sessions")
    op.drop_column("interview_sessions", "texts_erased_at")
    op.drop_column("interview_sessions", "texts_expire_at")
    op.drop_table("account_deletions")
    op.drop_index("ix_users_last_active_at", table_name="users")
    op.drop_column("users", "inactivity_notice_at")
    op.drop_column("users", "last_active_at")
