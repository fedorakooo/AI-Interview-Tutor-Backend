from uuid import UUID

from sqlalchemy.orm import Mapped, mapped_column

from platform_core.public import Base


class NoteORM(Base):
    __tablename__ = "sample_notes"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    text: Mapped[str]
