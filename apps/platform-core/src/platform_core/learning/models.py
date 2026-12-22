from datetime import date, datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from platform_core.platform.db.base import Base

LEVEL_VALUES = "level IN ('junior', 'middle', 'senior')"
LANGUAGE_VALUES = "language IN ('en', 'ru')"
FORMAT_VALUES = "('book', 'article', 'documentation')"


class SourceORM(Base):
    """One link of the catalogue file with the state of its regular check. A hidden link waits for a person."""

    __tablename__ = "sources"
    __table_args__ = (
        UniqueConstraint("url", name="uq_sources_url"),
        CheckConstraint(f"format IN {FORMAT_VALUES}", name="ck_sources_format"),
        CheckConstraint(LEVEL_VALUES, name="ck_sources_level"),
        CheckConstraint(LANGUAGE_VALUES, name="ck_sources_language"),
        CheckConstraint("(failures = 0) = (failing_since IS NULL)", name="ck_sources_failures"),
        Index("ix_sources_next_check_at", "next_check_at", postgresql_where=text("hidden_at IS NULL")),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    url: Mapped[str] = mapped_column(String(2000))
    title: Mapped[str] = mapped_column(String(300))
    format: Mapped[str] = mapped_column(String(16))
    level: Mapped[str] = mapped_column(String(16))
    language: Mapped[str] = mapped_column(String(2))
    catalogue_version: Mapped[int]
    next_check_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    available_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failing_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failures: Mapped[int] = mapped_column(server_default=text("0"))
    hidden_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SourceTopicORM(Base):
    """``topic_key`` is the key of a system template and the id of its topic."""

    __tablename__ = "source_topics"
    __table_args__ = (Index("ix_source_topics_topic_key", "topic_key"),)

    source_id: Mapped[UUID] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"), primary_key=True)
    topic_key: Mapped[str] = mapped_column(String(130), primary_key=True)


class SourcePreferenceORM(Base):
    """The favourite format of one person. Without a row there is none."""

    __tablename__ = "source_preferences"
    __table_args__ = (CheckConstraint(f"preferred_format IN {FORMAT_VALUES}", name="ck_source_preferences_format"),)

    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    preferred_format: Mapped[str] = mapped_column(String(16))


class SourceMatchORM(Base):
    """A close topic of the catalogue that a model has chosen. It holds ids only, never a title."""

    __tablename__ = "source_matches"
    __table_args__ = (
        CheckConstraint(LEVEL_VALUES, name="ck_source_matches_level"),
        CheckConstraint(LANGUAGE_VALUES, name="ck_source_matches_language"),
        Index("ix_source_matches_workspace_id", "workspace_id"),
    )

    topic_key: Mapped[str] = mapped_column(String(130), primary_key=True)
    level: Mapped[str] = mapped_column(String(16), primary_key=True)
    language: Mapped[str] = mapped_column(String(2), primary_key=True)
    workspace_id: Mapped[UUID | None] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    matched_key: Mapped[str | None] = mapped_column(String(130))
    offer: Mapped[str] = mapped_column(String(64))
    matched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class SourceMatchRequestORM(Base):
    """A finished interview whose weak topics have not been compared with the catalogue yet."""

    __tablename__ = "source_match_requests"
    __table_args__ = (Index("ix_source_match_requests_due_at", "due_at"),)

    session_id: Mapped[UUID] = mapped_column(ForeignKey("interview_sessions.id", ondelete="CASCADE"), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class SourceDemandORM(Base):
    """How often the catalogue had no source for a weak topic.

    A row names a topic only when it is from a system template. The topics of organizations and of pasted texts are
    counted together without their titles, because a title can repeat private text.
    """

    __tablename__ = "source_demand"
    __table_args__ = (
        CheckConstraint(LEVEL_VALUES, name="ck_source_demand_level"),
        CheckConstraint(LANGUAGE_VALUES, name="ck_source_demand_language"),
    )

    topic_key: Mapped[str] = mapped_column(String(130), primary_key=True)
    level: Mapped[str] = mapped_column(String(16), primary_key=True)
    language: Mapped[str] = mapped_column(String(2), primary_key=True)
    reports: Mapped[int]
    last_reported_on: Mapped[date]
