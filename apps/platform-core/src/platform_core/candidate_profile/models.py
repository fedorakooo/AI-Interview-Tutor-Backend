from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from platform_core.platform.db.base import Base


class CvDocumentORM(Base):
    """The foreign keys refuse a cascade on purpose: a row that disappears silently would leave its file behind."""

    __tablename__ = "cv_documents"
    __table_args__ = (
        CheckConstraint("status IN ('pending', 'completed', 'failed')", name="ck_cv_documents_status"),
        CheckConstraint("(status = 'completed') = (data IS NOT NULL)", name="ck_cv_documents_data"),
        CheckConstraint("(data IS NULL) = (schema_version IS NULL)", name="ck_cv_documents_schema_version"),
        CheckConstraint("(status = 'failed') = (error_code IS NOT NULL)", name="ck_cv_documents_error_code"),
        Index("ix_cv_documents_workspace_id_user_id", "workspace_id", "user_id"),
        Index("ix_cv_documents_user_id", "user_id"),
        Index("ix_cv_documents_pending", "analysis_requested_at", postgresql_where=text("status = 'pending'")),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="RESTRICT"))
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    correlation_id: Mapped[UUID] = mapped_column(unique=True)
    object_key: Mapped[str] = mapped_column(String(512), unique=True)
    original_filename: Mapped[str | None] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(16))
    error_code: Mapped[str | None] = mapped_column(String(64))
    data: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    schema_version: Mapped[int | None]
    analysis_requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    analysis_repeats: Mapped[int] = mapped_column(server_default=text("0"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class CvFileDeletionORM(Base):
    """A file that must disappear from the storage. It has no foreign keys, so it outlives the CV and the account."""

    __tablename__ = "cv_file_deletions"
    __table_args__ = (Index("ix_cv_file_deletions_next_attempt_at", "next_attempt_at"),)

    object_key: Mapped[str] = mapped_column(String(512), primary_key=True)
    attempts: Mapped[int] = mapped_column(server_default=text("0"))
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class LegacyCvResultORM(Base):
    """TEMP(step-5.12): the result for a CV of the hiring flow, whose upload belongs to user-management-service.

    An erased result stays as an empty row, so a late message cannot bring the data back.
    """

    __tablename__ = "legacy_cv_results"
    __table_args__ = (
        CheckConstraint("status IN ('completed', 'failed', 'erased')", name="ck_legacy_cv_results_status"),
        CheckConstraint("(status = 'completed') = (data IS NOT NULL)", name="ck_legacy_cv_results_data"),
    )

    correlation_id: Mapped[UUID] = mapped_column(primary_key=True)
    status: Mapped[str] = mapped_column(String(16))
    error_code: Mapped[str | None] = mapped_column(String(64))
    data: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    schema_version: Mapped[int | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
