from dataclasses import dataclass
from datetime import datetime
from uuid import UUID


@dataclass(frozen=True, kw_only=True)
class CoreEventBase:
    event_id: UUID
    occurred_at: datetime
    correlation_id: UUID
    workspace_id: UUID
    session_id: UUID
