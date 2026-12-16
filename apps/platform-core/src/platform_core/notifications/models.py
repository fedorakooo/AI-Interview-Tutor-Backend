from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, text
from sqlalchemy.orm import Mapped, mapped_column

from platform_core.platform.db.base import Base

UTC_NOW = text("TIMEZONE('utc', now())")


class NotificationPreferenceORM(Base):
    """The choice of one user. Without a row the defaults apply."""

    __tablename__ = "notification_preferences"
    __table_args__ = (
        CheckConstraint(
            "quiet_hours_start IS NULL OR quiet_hours_end IS NULL OR quiet_hours_start <> quiet_hours_end",
            name="ck_notification_preferences_quiet_hours_not_equal",
        ),
    )

    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    email_product: Mapped[bool] = mapped_column(server_default="true")
    email_marketing: Mapped[bool] = mapped_column(server_default="false")
    email_interview_complete: Mapped[bool] = mapped_column(server_default="true")
    email_plan_ready: Mapped[bool] = mapped_column(server_default="true")
    email_weekly_digest: Mapped[bool] = mapped_column(server_default="true")
    in_app: Mapped[bool] = mapped_column(server_default="true")
    quiet_hours_start: Mapped[int | None]
    quiet_hours_end: Mapped[int | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=UTC_NOW)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=UTC_NOW)
