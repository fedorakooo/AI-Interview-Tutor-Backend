from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import BigInteger, DateTime, Identity, Index, String, UniqueConstraint, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from platform_core.platform.db.base import Base


class OutboxMessageORM(Base):
    """A message that is stored together with the business change and published later."""

    __tablename__ = "outbox_messages"
    __table_args__ = (
        UniqueConstraint("exchange", "routing_key", "message_id", name="uq_outbox_messages_destination_message"),
        Index("ix_outbox_messages_pending", "id", postgresql_where=text("published_at IS NULL")),
        Index("ix_outbox_messages_published_at", "published_at", postgresql_where=text("published_at IS NOT NULL")),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    message_id: Mapped[UUID]
    message_type: Mapped[str] = mapped_column(String(96))
    exchange: Mapped[str] = mapped_column(String(128))
    routing_key: Mapped[str] = mapped_column(String(255))
    body: Mapped[dict[str, Any]] = mapped_column(JSONB)
    # The body holds a secret or personal data, such as a link with a token or the path of a CV, so it is erased as soon
    # as the message is published.
    is_sensitive: Mapped[bool] = mapped_column(server_default=text("false"))
    # A sensitive message that is still not published at this moment is useless and is deleted.
    secret_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(server_default=text("0"))
    last_error: Mapped[str | None] = mapped_column(String(128))
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class InboxMessageORM(Base):
    """An event that a consumer has already processed."""

    __tablename__ = "inbox_messages"

    consumer: Mapped[str] = mapped_column(String(128), primary_key=True)
    event_id: Mapped[UUID] = mapped_column(primary_key=True)
    event_type: Mapped[str] = mapped_column(String(96))
    processed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
