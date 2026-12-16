import json
from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from test_database_roles import run


@dataclass(frozen=True)
class JournalEvent:
    seq: int
    event_id: str
    event_type: str
    text: str | None = None
    turn_id: str | None = None
    # Only an evidence event has it: the seq of the answer that the evidence comes from.
    answer_seq: int | None = None


class IJournalReader(ABC):
    """Read access to the stored session journals."""

    @abstractmethod
    def ensure_ready(self) -> None:
        """Raise RuntimeError when the storage of the journal does not exist."""

    @abstractmethod
    def read(self, session_ids: Sequence[str]) -> dict[str, list[JournalEvent]]:
        """Return the events of every session in the order of their seq."""


class PostgresJournalReader(IJournalReader):
    """Reads interview.session_events with the role of the Runtime."""

    TABLE = "interview.session_events"

    def ensure_ready(self) -> None:
        [row] = run("interview_app", f"SELECT to_regclass('{self.TABLE}') IS NOT NULL AS found")
        if not row["found"]:
            raise RuntimeError(f"The table {self.TABLE} does not exist: plan step 4.2 is not in the images")

    def read(self, session_ids: Sequence[str]) -> dict[str, list[JournalEvent]]:
        ids = ", ".join(f"'{UUID(session_id)}'" for session_id in session_ids)
        rows = run(
            "interview_app",
            "SELECT session_id::text AS session_id, seq, event_id::text AS event_id, event_type,"
            f" payload::text AS payload FROM {self.TABLE} WHERE session_id::text IN ({ids}) ORDER BY session_id, seq",
        )
        journals: dict[str, list[JournalEvent]] = {session_id: [] for session_id in session_ids}
        for row in rows:
            journals[row["session_id"]].append(_to_event(row))
        return journals


def _to_event(row: Any) -> JournalEvent:
    payload = json.loads(row["payload"])
    return JournalEvent(
        seq=row["seq"],
        event_id=row["event_id"],
        event_type=row["event_type"],
        text=payload.get("text"),
        turn_id=payload.get("turn_id"),
        answer_seq=(payload.get("evidence") or {}).get("answer_seq"),
    )
