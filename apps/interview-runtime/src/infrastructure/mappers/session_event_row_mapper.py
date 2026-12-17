from collections.abc import Mapping
from typing import Any

from src.domain.events.session_event import SessionEvent
from src.infrastructure.mappers.session_event_mapper import SessionEventMapper

SCHEMA_VERSION = 1
# These fields of the document have their own columns, and attempt_id repeats the session id.
COLUMN_FIELDS = frozenset({"session_id", "attempt_id", "seq", "event_id", "type", "occurred_at"})


class SessionEventRowMapper:
    @staticmethod
    def to_row(event: SessionEvent) -> dict[str, Any]:
        document = SessionEventMapper.to_document(event)
        return {
            "session_id": event.session_id,
            "seq": event.seq,
            "event_id": event.event_id,
            "event_type": document["type"],
            "schema_version": SCHEMA_VERSION,
            "payload": {key: value for key, value in document.items() if key not in COLUMN_FIELDS},
            "occurred_at": event.occurred_at,
        }

    @staticmethod
    def to_domain(row: Mapping[Any, Any]) -> SessionEvent:
        return SessionEventMapper.from_document(
            {
                **row["payload"],
                "session_id": str(row["session_id"]),
                "attempt_id": row["session_id"],
                "seq": row["seq"],
                "event_id": row["event_id"],
                "type": row["event_type"],
                "occurred_at": row["occurred_at"],
            }
        )
