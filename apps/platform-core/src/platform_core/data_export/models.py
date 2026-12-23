from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from platform_core.platform.db.base import Base


class DataExportORM(Base):
    """The last copy of the personal data that a person asked for. A new request replaces it.

    The link holds a random token, and the row keeps only its hash.
    """

    __tablename__ = "data_exports"
    __table_args__ = (
        UniqueConstraint("user_id", name="uq_data_exports_user_id"),
        UniqueConstraint("token_hash", name="uq_data_exports_token_hash"),
        CheckConstraint("status IN ('pending', 'ready', 'failed')", name="ck_data_exports_status"),
        CheckConstraint("(status = 'pending') = (next_attempt_at IS NOT NULL)", name="ck_data_exports_next_attempt"),
        CheckConstraint("(status = 'pending') = (expires_at IS NULL)", name="ck_data_exports_expires_at"),
        CheckConstraint("(token_hash IS NULL) = (link_expires_at IS NULL)", name="ck_data_exports_link"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    status: Mapped[str] = mapped_column(String(16))
    object_key: Mapped[str] = mapped_column(String(512))
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(server_default=text("0"))
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    token_hash: Mapped[str | None] = mapped_column(String(64))
    link_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
