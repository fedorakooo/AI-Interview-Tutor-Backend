"""Add the knowledge profiles: the skills of a person in one workspace and the evidence of the finished interviews.

Revision ID: d2f4a6c8e0b3
Revises: c8e0a2b4d6f7
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from platform_core.platform.db.workspace_isolation import isolate_by_parent, isolate_by_workspace, remove_isolation

revision: str = "d2f4a6c8e0b3"
down_revision: Union[str, None] = "c8e0a2b4d6f7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# The evidence disappears by cascade in many ways, and a skill without evidence would keep the name of a deleted topic.
# The lock makes the second statement see the evidence that a parallel transaction has just added.
DELETE_EMPTY_SKILL = """
CREATE FUNCTION delete_skill_without_evidence() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    PERFORM FROM skills WHERE id = OLD.skill_id FOR UPDATE;
    DELETE FROM skills
    WHERE id = OLD.skill_id AND NOT EXISTS (SELECT FROM skill_evidence WHERE skill_id = OLD.skill_id);
    RETURN NULL;
END $$
"""
DELETE_EMPTY_SKILL_TRIGGER = """
CREATE TRIGGER delete_skill_without_evidence AFTER DELETE ON skill_evidence
FOR EACH ROW EXECUTE FUNCTION delete_skill_without_evidence()
"""

# The reports that are finished already send no event again, so the consumer of the profiles gets it for them.
PROFILES_QUEUE = "platform-core.knowledge-profiles"
REPLAY_REPORTS = f"""
WITH reports AS MATERIALIZED (
    SELECT gen_random_uuid() AS event_id, id, session_id, workspace_id, created_at
    FROM assessments
    WHERE status IN ('ready', 'ready_without_narrative') AND user_id IS NOT NULL
)
INSERT INTO outbox_messages (message_id, message_type, exchange, routing_key, body)
SELECT event_id, 'InterviewReportReady', '', '{PROFILES_QUEUE}', jsonb_build_object(
    'event_id', event_id,
    'event_type', 'interview_report.ready',
    'schema_version', 1,
    'occurred_at', now(),
    'correlation_id', event_id,
    'workspace_id', workspace_id,
    'payload', jsonb_build_object('assessment_id', id, 'session_id', session_id)
)
FROM reports
ORDER BY created_at
"""


def upgrade() -> None:
    op.create_table(
        "knowledge_profiles",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("workspace_id", "user_id", name="uq_knowledge_profiles_workspace_id_user_id"),
    )
    op.create_index("ix_knowledge_profiles_user_id", "knowledge_profiles", ["user_id"])
    op.create_table(
        "skills",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("profile_id", sa.Uuid(), sa.ForeignKey("knowledge_profiles.id", ondelete="CASCADE"), nullable=False),
        sa.Column("key", sa.String(200), nullable=False),
        sa.UniqueConstraint("profile_id", "key", name="uq_skills_profile_id_key"),
    )
    op.create_table(
        "skill_evidence",
        sa.Column(
            "session_id", sa.Uuid(), sa.ForeignKey("interview_sessions.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column("topic_id", sa.String(64), primary_key=True),
        sa.Column("skill_id", sa.Uuid(), sa.ForeignKey("skills.id", ondelete="CASCADE"), nullable=False),
        sa.Column("title", sa.String(400), nullable=False),
        sa.Column("result", sa.String(16), nullable=False),
        sa.Column("is_assisted", sa.Boolean(), nullable=False),
        sa.Column("source", sa.String(32), nullable=False),
        sa.Column("interview_level", sa.String(16), nullable=False),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("algorithm_version", sa.String(64), nullable=False),
        sa.CheckConstraint("result IN ('strong', 'adequate', 'weak', 'not_assessed')", name="ck_skill_evidence_result"),
        sa.CheckConstraint(
            "source IN ('system_template', 'organization_template', 'generated')", name="ck_skill_evidence_source"
        ),
        sa.CheckConstraint(
            "interview_level IN ('junior', 'middle', 'senior')", name="ck_skill_evidence_interview_level"
        ),
    )
    op.create_index("ix_skill_evidence_skill_id", "skill_evidence", ["skill_id"])
    op.execute(DELETE_EMPTY_SKILL)
    op.execute(DELETE_EMPTY_SKILL_TRIGGER)
    for statement in (
        *isolate_by_workspace("knowledge_profiles"),
        *isolate_by_parent("skills", "profile_id", "knowledge_profiles"),
        *isolate_by_parent("skill_evidence", "skill_id", "skills"),
    ):
        op.execute(statement)
    op.execute(REPLAY_REPORTS)


def downgrade() -> None:
    """The profiles come back from the stored reports with the next upgrade."""
    op.execute(f"DELETE FROM outbox_messages WHERE routing_key = '{PROFILES_QUEUE}' AND published_at IS NULL")
    for table in ("skill_evidence", "skills", "knowledge_profiles"):
        for statement in remove_isolation(table):
            op.execute(statement)
        op.drop_table(table)
    op.execute("DROP FUNCTION delete_skill_without_evidence()")
