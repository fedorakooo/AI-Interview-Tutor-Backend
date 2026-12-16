from datetime import datetime
from uuid import UUID

from sqlalchemy import DateTime, ForeignKey, String, func, text
from sqlalchemy.orm import Mapped, mapped_column

from platform_core.identity.legacy_roles import UserRole
from platform_core.platform.db.base import Base

UTC_NOW = text("TIMEZONE('utc', now())")


class UserORM(Base):
    __tablename__ = "users"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    first_name: Mapped[str]
    second_name: Mapped[str]
    username: Mapped[str] = mapped_column(unique=True)
    hashed_password: Mapped[str]
    phone_number: Mapped[str] = mapped_column(unique=True)
    email: Mapped[str] = mapped_column(unique=True)
    role: Mapped[UserRole]
    is_blocked: Mapped[bool] = mapped_column(default=False)
    is_email_verified: Mapped[bool] = mapped_column(server_default=text("false"))
    subscription_tier: Mapped[str] = mapped_column(String(32), server_default="free")
    mfa_secret: Mapped[str | None] = mapped_column(String(128))
    auth_version: Mapped[int] = mapped_column(server_default="0")
    created_at: Mapped[datetime] = mapped_column(server_default=UTC_NOW)
    modified_at: Mapped[datetime] = mapped_column(server_default=UTC_NOW, onupdate=UTC_NOW)


class ConsentORM(Base):
    """Every accepted version stays as the proof of the consent."""

    __tablename__ = "consents"

    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    kind: Mapped[str] = mapped_column(String(32), primary_key=True)
    document_version: Mapped[str] = mapped_column(String(32), primary_key=True)
    accepted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
