from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from platform_core.platform.db.base import Base


class AssessmentORM(Base):
    """The state of a report and its overall score. Texts and quotes are in ``assessment_details``.

    The unique session gives one report for any number of repeated messages. The scores of a deleted account stay
    without ``user_id``.
    """

    __tablename__ = "assessments"
    __table_args__ = (
        UniqueConstraint("session_id", name="uq_assessments_session_id"),
        CheckConstraint(
            "status IN ('collecting', 'generating', 'ready', 'ready_without_narrative', 'not_assessed', 'failed')",
            name="ck_assessments_status",
        ),
        CheckConstraint(
            "(status IN ('collecting', 'generating')) = (due_at IS NOT NULL)", name="ck_assessments_due_at"
        ),
        CheckConstraint(
            "(status IN ('generating', 'ready', 'ready_without_narrative'))"
            " = (is_partial IS NOT NULL AND template_version IS NOT NULL AND algorithm_version IS NOT NULL)",
            name="ck_assessments_scored",
        ),
        CheckConstraint("(overall_score IS NULL) = (is_partial IS NOT FALSE)", name="ck_assessments_partial"),
        CheckConstraint("overall_score BETWEEN 0 AND 100", name="ck_assessments_overall_score"),
        CheckConstraint("(status = 'failed') = (failure_code IS NOT NULL)", name="ck_assessments_failure_code"),
        Index("ix_assessments_status_due_at", "status", "due_at", postgresql_where=text("due_at IS NOT NULL")),
        Index("ix_assessments_workspace_id", "workspace_id"),
        Index("ix_assessments_user_id", "user_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    session_id: Mapped[UUID] = mapped_column(ForeignKey("interview_sessions.id", ondelete="CASCADE"))
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    user_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    status: Mapped[str] = mapped_column(String(32))
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    requests: Mapped[int]
    overall_score: Mapped[int | None]
    is_partial: Mapped[bool | None]
    template_version: Mapped[int | None]
    algorithm_version: Mapped[str | None] = mapped_column(String(64))
    failure_code: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AssessmentTopicORM(Base):
    """The verdict of one topic. ``topic_id`` is the stable id from the template."""

    __tablename__ = "assessment_topics"
    __table_args__ = (
        CheckConstraint(
            "verdict IN ('strong', 'adequate', 'weak', 'not_assessed')", name="ck_assessment_topics_verdict"
        ),
    )

    assessment_id: Mapped[UUID] = mapped_column(ForeignKey("assessments.id", ondelete="CASCADE"), primary_key=True)
    topic_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    position: Mapped[int]
    title: Mapped[str] = mapped_column(String(200))
    required: Mapped[bool]
    weight: Mapped[int]
    verdict: Mapped[str] = mapped_column(String(16))


class AssessmentDetailsORM(Base):
    """The quotes of the person and every text of the report. They are deleted earlier than the scores."""

    __tablename__ = "assessment_details"
    __table_args__ = (
        CheckConstraint("(prompt_version IS NULL) = (model IS NULL)", name="ck_assessment_details_texts"),
    )

    assessment_id: Mapped[UUID] = mapped_column(ForeignKey("assessments.id", ondelete="CASCADE"), primary_key=True)
    summary: Mapped[str] = mapped_column(Text)
    topics: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    prompt_version: Mapped[str | None] = mapped_column(String(64))
    model: Mapped[str | None] = mapped_column(String(200))


class AssessmentFeedbackORM(Base):
    """The complaint of the person about their own report. The platform team reads it."""

    __tablename__ = "assessment_feedback"
    __table_args__ = (
        UniqueConstraint("assessment_id", name="uq_assessment_feedback_assessment_id"),
        Index("ix_assessment_feedback_created_at", "created_at"),
        Index("ix_assessment_feedback_user_id", "user_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    assessment_id: Mapped[UUID] = mapped_column(ForeignKey("assessments.id", ondelete="CASCADE"))
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    comment: Mapped[str] = mapped_column(Text)
    transcript_access_granted: Mapped[bool] = mapped_column(server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
