from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID


@dataclass(frozen=True, kw_only=True)
class AssessmentCompleted:
    event_id: UUID
    occurred_at: datetime
    correlation_id: UUID
    session_id: UUID
    source_reference: Mapping[str, str]
    report_reference: str
    report_version: int = 1
