from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, UniqueConstraint, text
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
