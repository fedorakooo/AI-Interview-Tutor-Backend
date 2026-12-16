from dataclasses import dataclass
from datetime import datetime
from uuid import UUID


@dataclass(frozen=True)
class CvDocument:
    id: UUID
    correlation_id: UUID
    status: str
    original_filename: str | None
    created_at: datetime
