from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, Enum, ForeignKey, Index, String, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column

from platform_core.identity.entities import PlatformRole
from platform_core.platform.db.base import Base

UTC_NOW = text("TIMEZONE('utc', now())")


class UserORM(Base):
    __tablename__ = "users"
    __table_args__ = (Index("ix_users_last_active_at", "last_active_at"),)

    id: Mapped[UUID] = mapped_column(primary_key=True)
    first_name: Mapped[str]
    second_name: Mapped[str]
    username: Mapped[str] = mapped_column(unique=True)
    hashed_password: Mapped[str]
    phone_number: Mapped[str] = mapped_column(unique=True)
    email: Mapped[str] = mapped_column(unique=True)
    role: Mapped[PlatformRole] = mapped_column(Enum(PlatformRole, name="userrole"))
    is_blocked: Mapped[bool] = mapped_column(default=False)
    is_email_verified: Mapped[bool] = mapped_column(server_default=text("false"))
    mfa_secret: Mapped[str | None] = mapped_column(String(128))
    auth_version: Mapped[int] = mapped_column(server_default="0")
    created_at: Mapped[datetime] = mapped_column(server_default=UTC_NOW)
    modified_at: Mapped[datetime] = mapped_column(server_default=UTC_NOW, onupdate=UTC_NOW)
    # About a day exact, because a sign-in writes it only when it is older than that.
    last_active_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    inactivity_notice_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RecoveryCodeORM(Base):
    __tablename__ = "mfa_recovery_codes"

    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    digest: Mapped[str] = mapped_column(String(64), primary_key=True)


class ConsentORM(Base):
    """Every accepted version stays as the proof of the consent."""

    __tablename__ = "consents"

    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    kind: Mapped[str] = mapped_column(String(32), primary_key=True)
    document_version: Mapped[str] = mapped_column(String(32), primary_key=True)
    accepted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AccountDeletionORM(Base):
    """One deleted account. It has no foreign key and no personal data, so it stays as the proof of the deletion."""

    __tablename__ = "account_deletions"
    __table_args__ = (
        UniqueConstraint("user_id", name="uq_account_deletions_user_id"),
        CheckConstraint("reason IN ('requested', 'inactive')", name="ck_account_deletions_reason"),
        CheckConstraint("status IN ('erasing', 'completed')", name="ck_account_deletions_status"),
        CheckConstraint(
            "(status = 'completed') = (completed_at IS NOT NULL)", name="ck_account_deletions_completed_at"
        ),
        Index("ix_account_deletions_erasing", "requested_at", postgresql_where=text("status = 'erasing'")),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    user_id: Mapped[UUID]
    reason: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16))
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
