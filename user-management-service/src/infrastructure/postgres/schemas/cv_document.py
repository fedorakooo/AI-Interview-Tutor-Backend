from datetime import datetime
from uuid import UUID

from sqlalchemy import DateTime, String
from sqlalchemy.orm import Mapped, mapped_column

from src.infrastructure.postgres.database import Base


class CvDocumentORM(Base):
    """The columns that the data export reads. Platform Core owns the table, so this service never writes to it."""

    __tablename__ = "cv_documents"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    user_id: Mapped[UUID]
    correlation_id: Mapped[UUID]
    original_filename: Mapped[str | None] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
