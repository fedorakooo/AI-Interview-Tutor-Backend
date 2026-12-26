from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from platform_core.platform.db.base import Base


class KnowledgeProfileORM(Base):
    """One person has a separate profile in every workspace. It goes with its last skill, the account or the workspace."""

    __tablename__ = "knowledge_profiles"
    __table_args__ = (
        UniqueConstraint("workspace_id", "user_id", name="uq_knowledge_profiles_workspace_id_user_id"),
        Index("ix_knowledge_profiles_user_id", "user_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class SkillORM(Base):
    """A skill of one profile. The level is not here: it follows from the evidence.

    A trigger of the database deletes the skill together with its last evidence.
    """

    __tablename__ = "skills"
    __table_args__ = (UniqueConstraint("profile_id", "key", name="uq_skills_profile_id_key"),)

    id: Mapped[UUID] = mapped_column(primary_key=True)
    profile_id: Mapped[UUID] = mapped_column(ForeignKey("knowledge_profiles.id", ondelete="CASCADE"))
    key: Mapped[str] = mapped_column(String(200))


class SkillEvidenceORM(Base):
    """The result of one topic of one interview. It disappears with the interview, and so does its effect."""

    __tablename__ = "skill_evidence"
    __table_args__ = (
        CheckConstraint("result IN ('strong', 'adequate', 'weak', 'not_assessed')", name="ck_skill_evidence_result"),
        CheckConstraint(
            "source IN ('system_template', 'organization_template', 'generated')", name="ck_skill_evidence_source"
        ),
        CheckConstraint("interview_level IN ('junior', 'middle', 'senior')", name="ck_skill_evidence_interview_level"),
        Index("ix_skill_evidence_skill_id", "skill_id"),
    )

    session_id: Mapped[UUID] = mapped_column(ForeignKey("interview_sessions.id", ondelete="CASCADE"), primary_key=True)
    topic_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    skill_id: Mapped[UUID] = mapped_column(ForeignKey("skills.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(String(400))
    result: Mapped[str] = mapped_column(String(16))
    is_assisted: Mapped[bool]
    source: Mapped[str] = mapped_column(String(32))
    interview_level: Mapped[str] = mapped_column(String(16))
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    algorithm_version: Mapped[str] = mapped_column(String(64))
