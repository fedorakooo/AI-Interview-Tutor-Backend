from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, UniqueConstraint, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from platform_core.platform.db.base import Base


class TrainingTemplateORM(Base):
    """A system template has a key of the catalogue and no workspace. Only an organization has drafts.

    ``created_by`` has no foreign key, because the template outlives the account of its author.
    """

    __tablename__ = "training_templates"
    __table_args__ = (
        CheckConstraint("(workspace_id IS NULL) = (catalogue_key IS NOT NULL)", name="ck_training_templates_owner"),
        CheckConstraint("(workspace_id IS NULL) = (created_by IS NULL)", name="ck_training_templates_created_by"),
        CheckConstraint(
            "workspace_id IS NOT NULL OR (draft IS NULL AND archived_at IS NULL)", name="ck_training_templates_system"
        ),
        CheckConstraint("draft IS NOT NULL OR NOT draft_needs_review", name="ck_training_templates_review"),
        CheckConstraint("latest_version >= 0", name="ck_training_templates_latest_version"),
        Index("ix_training_templates_workspace_id_created_at", "workspace_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    workspace_id: Mapped[UUID | None] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    catalogue_key: Mapped[str | None] = mapped_column(String(64), unique=True)
    draft: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    draft_needs_review: Mapped[bool] = mapped_column(server_default=text("false"))
    latest_version: Mapped[int] = mapped_column(server_default=text("0"))
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[UUID | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class TrainingTemplateVersionORM(Base):
    """A trigger of the migration refuses every UPDATE of this table, so a column that changes cannot live here."""

    __tablename__ = "training_template_versions"
    __table_args__ = (
        UniqueConstraint("template_id", "number", name="uq_training_template_versions_template_id_number"),
        CheckConstraint("number > 0", name="ck_training_template_versions_number"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    template_id: Mapped[UUID] = mapped_column(ForeignKey("training_templates.id", ondelete="CASCADE"))
    number: Mapped[int]
    content: Mapped[dict[str, Any]] = mapped_column(JSONB)
    published_by: Mapped[UUID | None]
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class InterviewDraftORM(Base):
    """A draft lives for a short time: it goes with its interview, after its expiry or with its owner."""

    __tablename__ = "interview_drafts"
    __table_args__ = (Index("ix_interview_drafts_expires_at", "expires_at"),)

    id: Mapped[UUID] = mapped_column(primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    content: Mapped[dict[str, Any]] = mapped_column(JSONB)
    topic_reasons: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class DraftAttemptORM(Base):
    """One request for a draft from a text, also a failed one."""

    __tablename__ = "training_draft_attempts"
    __table_args__ = (Index("ix_training_draft_attempts_user_id_attempted_at", "user_id", "attempted_at"),)

    id: Mapped[UUID] = mapped_column(primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    attempted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class InterviewSessionORM(Base):
    """The session keeps its context, so later changes of the template or the CV do not reach it.

    A deleted workspace takes its sessions and its templates with it. Otherwise a version with sessions stays. The
    partial indexes serve the rule of one active session and the searches for the overdue rows.

    ``texts_expire_at`` is set when the person leaves the organization, and a return before it clears it. After it the
    transcript and the texts of the report are erased, and ``texts_erased_at`` is set.
    """

    __tablename__ = "interview_sessions"
    __table_args__ = (
        UniqueConstraint(
            "workspace_id", "user_id", "idempotency_key", name="uq_interview_sessions_workspace_id_user_id_key"
        ),
        CheckConstraint(
            "status IN ('created', 'in_progress', 'completed', 'abandoned', 'failed', 'expired')",
            name="ck_interview_sessions_status",
        ),
        CheckConstraint("(source_kind IS NULL) = (source_id IS NULL)", name="ck_interview_sessions_source"),
        CheckConstraint("user_id IS NOT NULL OR context IS NULL", name="ck_interview_sessions_erased"),
        CheckConstraint("user_id IS NOT NULL OR topic_reasons IS NULL", name="ck_interview_sessions_reasons_erased"),
        Index(
            "uq_interview_sessions_active",
            "workspace_id",
            "user_id",
            unique=True,
            postgresql_where=text("status IN ('created', 'in_progress')"),
        ),
        Index("ix_interview_sessions_start_deadline", "start_deadline", postgresql_where=text("status = 'created'")),
        Index("ix_interview_sessions_user_id", "user_id"),
        Index(
            "ix_interview_sessions_source", "source_id", "source_kind", postgresql_where=text("source_id IS NOT NULL")
        ),
        Index(
            "ix_interview_sessions_texts_expire_at",
            "texts_expire_at",
            postgresql_where=text("texts_expire_at IS NOT NULL"),
        ),
        Index("ix_interview_sessions_template_version_id", "template_version_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    user_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    template_version_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("training_template_versions.id", ondelete="RESTRICT")
    )
    title: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(16))
    source_kind: Mapped[str | None] = mapped_column(String(64))
    source_id: Mapped[UUID | None]
    context: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    topic_reasons: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    idempotency_key: Mapped[str] = mapped_column(String(255))
    request_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    start_deadline: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    texts_expire_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    texts_erased_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RuntimeErasureORM(Base):
    """A session whose data must disappear from Interview Runtime. The row outlives the session."""

    __tablename__ = "runtime_erasures"
    __table_args__ = (
        Index("ix_runtime_erasures_next_attempt_at", "next_attempt_at"),
        Index("ix_runtime_erasures_user_id", "user_id"),
    )

    session_id: Mapped[UUID] = mapped_column(primary_key=True)
    user_id: Mapped[UUID | None]
    only_cv: Mapped[bool] = mapped_column(server_default=text("false"))
    attempts: Mapped[int] = mapped_column(server_default=text("0"))
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
