"""Remove the tables of the hiring flow and give the platform roles their own names.

The data of the hiring flow is lost: make a backup and check it before this revision. The organizations, the plans and
the CVs of the users live in the tables of Core since b4d6f8a0c2e4, c5e7a9b1d3f6 and e1a3c5d7f9b2. The revision stops
when an organization or its member is missing there.

Revision ID: d0f2a4b6c8e1
Revises: c8e0a2b4d6f7
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "d0f2a4b6c8e1"
down_revision: Union[str, None] = "c8e0a2b4d6f7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# An organization whose closed workspace was erased could stay in the old table, and it must not come back.
REQUIRE_COPIED_ORGANIZATIONS = """
DO $$
DECLARE missing text;
BEGIN
    SELECT string_agg(o.id::text, ', ') INTO missing FROM organizations o
    WHERE NOT EXISTS (SELECT FROM workspaces w WHERE w.id = o.id AND w.kind = 'organization')
        AND NOT EXISTS (SELECT FROM audit_records a WHERE a.action = 'workspace.erased' AND a.target_id = o.id);
    IF missing IS NOT NULL THEN
        RAISE EXCEPTION 'These organizations have no workspace, so nothing was removed: %', missing;
    END IF;
    SELECT string_agg(m.organization_id || '/' || m.user_id, ', ') INTO missing FROM organization_members m
    JOIN workspaces w ON w.id = m.organization_id
    WHERE NOT EXISTS (
        SELECT FROM workspace_members n WHERE n.workspace_id = m.organization_id AND n.user_id = m.user_id
    );
    IF missing IS NOT NULL THEN
        RAISE EXCEPTION 'These members of organizations are not in the workspace, so nothing was removed: %', missing;
    END IF;
END $$
"""
# From the tables that refer to others to the ones they refer to.
TABLES = (
    "human_decision_history",
    "human_decisions",
    "assessment_cv_uploads",
    "candidate_attempts",
    "candidate_invitations",
    "assessment_templates",
    "vacancies",
    "assessment_outbox",
    "audit_log",
    "processed_events",
    "legacy_cv_results",
    "user_cv_uploads",
    "organization_members",
    "organizations",
    "referral_codes",
    "admin_audit_logs",
)
# The access tokens carry the name of the role. A token with the old name stops working, so its owner logs in again.
RENAME_ROLES = (
    "UPDATE users SET auth_version = auth_version + 1 WHERE role <> 'USER'",
    "ALTER TYPE userrole RENAME TO userrole_old",
    "CREATE TYPE userrole AS ENUM ('USER', 'PLATFORM_ADMIN')",
    "ALTER TABLE users ALTER COLUMN role TYPE userrole"
    " USING (CASE WHEN role = 'ADMIN' THEN 'PLATFORM_ADMIN' ELSE 'USER' END)::userrole",
    "DROP TYPE userrole_old",
)
RESTORE_ROLES = (
    "UPDATE users SET auth_version = auth_version + 1 WHERE role <> 'USER'",
    "ALTER TYPE userrole RENAME TO userrole_new",
    "CREATE TYPE userrole AS ENUM ('USER', 'ADMIN', 'MODERATOR')",
    "ALTER TABLE users ALTER COLUMN role TYPE userrole"
    " USING (CASE WHEN role = 'PLATFORM_ADMIN' THEN 'ADMIN' ELSE 'USER' END)::userrole",
    "DROP TYPE userrole_new",
)

NOW = "timestamptz NOT NULL DEFAULT timezone('utc', now())"
RESTORE_TABLES = (
    f"""CREATE TABLE admin_audit_logs (
        id uuid PRIMARY KEY, actor_user_id uuid NOT NULL, action varchar(64) NOT NULL, target_user_id uuid,
        metadata_json text, created_at {NOW}
    )""",
    "CREATE INDEX idx_admin_audit_logs_actor_created ON admin_audit_logs (actor_user_id, created_at)",
    f"""CREATE TABLE referral_codes (
        code varchar(32) PRIMARY KEY, owner_user_id uuid NOT NULL, credits integer NOT NULL DEFAULT 0,
        redemptions integer NOT NULL DEFAULT 0, created_at {NOW}
    )""",
    "CREATE INDEX idx_referral_codes_owner ON referral_codes (owner_user_id)",
    f"""CREATE TABLE organizations (
        id uuid PRIMARY KEY, name varchar(120) NOT NULL,
        owner_user_id uuid NOT NULL REFERENCES users (id) ON DELETE RESTRICT,
        plan varchar(32) NOT NULL DEFAULT 'free', retention_days integer NOT NULL DEFAULT 365,
        created_at {NOW}, updated_at {NOW}
    )""",
    "CREATE INDEX ix_organizations_owner_user_id ON organizations (owner_user_id)",
    f"""CREATE TABLE organization_members (
        organization_id uuid NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
        user_id uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
        role varchar(32) NOT NULL, status varchar(16) NOT NULL DEFAULT 'active',
        invited_by uuid REFERENCES users (id) ON DELETE SET NULL,
        created_at {NOW}, updated_at {NOW},
        CONSTRAINT uq_organization_members_organization_user PRIMARY KEY (organization_id, user_id),
        CONSTRAINT ck_organization_members_role CHECK (role IN ('admin', 'recruiter', 'hiring_manager')),
        CONSTRAINT ck_organization_members_status CHECK (status IN ('active', 'inactive'))
    )""",
    "CREATE INDEX ix_organization_members_user_id ON organization_members (user_id)",
    f"""CREATE TABLE user_cv_uploads (
        id uuid PRIMARY KEY, user_id uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
        correlation_id uuid NOT NULL UNIQUE, s3_object_key varchar(512) NOT NULL, original_filename varchar(255),
        status varchar(32) NOT NULL DEFAULT 'pending', error_code varchar(64), error_message text,
        mongo_document_id varchar(64), created_at {NOW}, updated_at {NOW}
    )""",
    "CREATE INDEX idx_user_cv_uploads_user_id_created_at ON user_cv_uploads (user_id, created_at)",
    """CREATE TABLE legacy_cv_results (
        correlation_id uuid PRIMARY KEY, status varchar(16) NOT NULL, error_code varchar(64), data jsonb,
        schema_version integer, created_at timestamptz NOT NULL DEFAULT now(),
        updated_at timestamptz NOT NULL DEFAULT now(),
        CONSTRAINT ck_legacy_cv_results_status CHECK (status IN ('completed', 'failed', 'erased')),
        CONSTRAINT ck_legacy_cv_results_data CHECK ((status = 'completed') = (data IS NOT NULL))
    )""",
    f"""CREATE TABLE processed_events (
        id uuid PRIMARY KEY, consumer_name varchar(96) NOT NULL, event_id uuid NOT NULL, processed_at {NOW},
        CONSTRAINT uq_processed_events_consumer_event UNIQUE (consumer_name, event_id)
    )""",
    f"""CREATE TABLE audit_log (
        id uuid PRIMARY KEY, actor_type varchar(32) NOT NULL, actor_id uuid, action varchar(96) NOT NULL,
        organization_id uuid, vacancy_id uuid, invitation_id uuid, attempt_id uuid,
        before jsonb, after jsonb, request_metadata jsonb, created_at {NOW}
    )""",
    f"""CREATE TABLE assessment_outbox (
        id uuid PRIMARY KEY, event_id uuid NOT NULL, event_type varchar(96) NOT NULL, payload jsonb NOT NULL,
        status varchar(16) NOT NULL DEFAULT 'pending', attempts integer NOT NULL DEFAULT 0,
        locked_until timestamptz, last_error varchar(512), published_at timestamptz, created_at {NOW},
        CONSTRAINT ck_assessment_outbox_status CHECK (status IN ('pending', 'dispatching', 'published')),
        CONSTRAINT uq_assessment_outbox_event UNIQUE (event_type, event_id)
    )""",
    "CREATE INDEX ix_assessment_outbox_event_id ON assessment_outbox (event_id)",
    "CREATE INDEX ix_assessment_outbox_pending ON assessment_outbox (status, created_at)",
    f"""CREATE TABLE vacancies (
        id uuid PRIMARY KEY, organization_id uuid NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
        title varchar(160) NOT NULL, job_description text NOT NULL, seniority varchar(64) NOT NULL,
        language varchar(16) NOT NULL, status varchar(16) NOT NULL DEFAULT 'draft',
        created_by uuid NOT NULL REFERENCES users (id) ON DELETE RESTRICT, active_template_version integer,
        created_at {NOW}, updated_at {NOW}
    )""",
    "CREATE INDEX ix_vacancies_organization_status ON vacancies (organization_id, status)",
    f"""CREATE TABLE assessment_templates (
        id uuid PRIMARY KEY, vacancy_id uuid NOT NULL REFERENCES vacancies (id) ON DELETE CASCADE,
        version integer NOT NULL, snapshot jsonb NOT NULL, status varchar(16) NOT NULL DEFAULT 'draft',
        created_by uuid NOT NULL REFERENCES users (id) ON DELETE RESTRICT, created_at {NOW},
        CONSTRAINT uq_assessment_templates_vacancy_version UNIQUE (vacancy_id, version)
    )""",
    f"""CREATE TABLE candidate_invitations (
        id uuid PRIMARY KEY, organization_id uuid NOT NULL REFERENCES organizations (id),
        vacancy_id uuid NOT NULL REFERENCES vacancies (id),
        template_id uuid NOT NULL REFERENCES assessment_templates (id), template_version integer NOT NULL,
        token_hash varchar(128) NOT NULL UNIQUE, candidate_email_normalized varchar(320) NOT NULL,
        expires_at timestamptz NOT NULL, max_attempts integer NOT NULL DEFAULT 1,
        attempts_started integer NOT NULL DEFAULT 0, status varchar(16) NOT NULL DEFAULT 'created',
        created_by uuid NOT NULL REFERENCES users (id), revoked_at timestamptz,
        revoked_by uuid REFERENCES users (id), created_at {NOW}
    )""",
    "CREATE INDEX ix_candidate_invitations_vacancy_status ON candidate_invitations (vacancy_id, status)",
    f"""CREATE TABLE candidate_attempts (
        id uuid PRIMARY KEY, invitation_id uuid NOT NULL REFERENCES candidate_invitations (id),
        candidate_email_normalized varchar(320) NOT NULL, candidate_display_name varchar(160),
        consent_version varchar(64) NOT NULL, consented_at timestamptz NOT NULL,
        status varchar(24) NOT NULL DEFAULT 'created', cv_correlation_id uuid UNIQUE,
        interview_session_id varchar(128), started_at timestamptz, completed_at timestamptz,
        failure_code varchar(64), created_at {NOW}, report_reference varchar(512), report_version integer
    )""",
    "CREATE INDEX ix_candidate_attempts_invitation_status ON candidate_attempts (invitation_id, status)",
    f"""CREATE TABLE assessment_cv_uploads (
        id uuid PRIMARY KEY, attempt_id uuid NOT NULL UNIQUE REFERENCES candidate_attempts (id) ON DELETE CASCADE,
        correlation_id uuid NOT NULL UNIQUE, s3_object_key varchar(512) NOT NULL, original_filename varchar(255),
        status varchar(32) NOT NULL DEFAULT 'pending', error_code varchar(64), error_message text,
        mongo_document_id varchar(64), created_at {NOW}, updated_at {NOW}
    )""",
    "CREATE INDEX ix_assessment_cv_uploads_attempt_id ON assessment_cv_uploads (attempt_id)",
    "CREATE INDEX ix_assessment_cv_uploads_correlation_id ON assessment_cv_uploads (correlation_id)",
    f"""CREATE TABLE human_decisions (
        id uuid PRIMARY KEY, attempt_id uuid NOT NULL UNIQUE REFERENCES candidate_attempts (id),
        decision varchar(24) NOT NULL, private_note text, actor_user_id uuid NOT NULL REFERENCES users (id),
        version integer NOT NULL DEFAULT 1, created_at {NOW}, updated_at {NOW}
    )""",
    f"""CREATE TABLE human_decision_history (
        id uuid PRIMARY KEY, attempt_id uuid NOT NULL REFERENCES candidate_attempts (id) ON DELETE CASCADE,
        decision varchar(24) NOT NULL, private_note text,
        actor_user_id uuid NOT NULL REFERENCES users (id) ON DELETE RESTRICT,
        version integer NOT NULL, created_at {NOW},
        CONSTRAINT uq_human_decision_history_attempt_version UNIQUE (attempt_id, version),
        CONSTRAINT ck_human_decision_history_decision
            CHECK (decision IN ('advance', 'hold', 'reject', 'needs_review'))
    )""",
    "CREATE INDEX ix_human_decision_history_attempt_created ON human_decision_history (attempt_id, created_at)",
)
# The older revisions restore the workspaces, the plans and the CVs from these copies.
REFILL_COPIES = (
    """INSERT INTO organizations (id, name, owner_user_id, plan, retention_days, created_at, updated_at)
    SELECT w.id, w.name, w.owner_user_id, CASE WHEN s.plan IN ('team', 'team_pilot') THEN 'team' ELSE 'free' END,
           w.retention_days, w.created_at, w.updated_at
    FROM workspaces w JOIN subscriptions s ON s.workspace_id = w.id WHERE w.kind = 'organization'""",
    """INSERT INTO organization_members (organization_id, user_id, role, status, created_at, updated_at)
    SELECT m.workspace_id, m.user_id, CASE WHEN m.role = 'member' THEN 'recruiter' ELSE 'admin' END,
           CASE WHEN w.status = 'active' THEN m.status ELSE 'inactive' END, m.joined_at,
           coalesce(w.closed_at, m.left_at, m.joined_at)
    FROM workspace_members m JOIN workspaces w ON w.id = m.workspace_id WHERE w.kind = 'organization'""",
    """UPDATE users u SET subscription_tier = 'pro'
    FROM workspaces w JOIN subscriptions s ON s.workspace_id = w.id
    WHERE w.owner_user_id = u.id AND w.kind = 'personal' AND s.plan = 'pro'""",
    """INSERT INTO user_cv_uploads (id, user_id, correlation_id, s3_object_key, original_filename, status, error_code,
                                 created_at, updated_at)
    SELECT c.id, c.user_id, c.correlation_id, c.object_key, c.original_filename, c.status, c.error_code,
           c.created_at, c.updated_at
    FROM cv_documents c JOIN workspaces w ON w.id = c.workspace_id WHERE w.kind = 'personal'""",
)


def upgrade() -> None:
    op.execute(REQUIRE_COPIED_ORGANIZATIONS)
    for table in TABLES:
        op.drop_table(table)
    op.drop_column("users", "subscription_tier")
    for statement in RENAME_ROLES:
        op.execute(statement)


def downgrade() -> None:
    """The tables come back without the data of the hiring flow. Only a backup has it."""
    for statement in RESTORE_ROLES:
        op.execute(statement)
    op.add_column("users", sa.Column("subscription_tier", sa.String(32), nullable=False, server_default="free"))
    for statement in (*RESTORE_TABLES, *REFILL_COPIES):
        op.execute(statement)
