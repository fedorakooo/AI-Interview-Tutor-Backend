"""Duration of event writes, taken from the statement log of PostgreSQL.

A write is a transaction that inserts into the journal. Its duration runs from the start of BEGIN to the end of COMMIT,
so it includes the flush of the WAL and the round trips between the statements. It does not include the wait for a free
connection of the pool, the round trip of BEGIN itself and the serialization of the event.
"""

import json
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

JOURNAL_ROLE = "interview_app"
DURATION_PATTERN = re.compile(
    r"duration: (?P<ms>[\d.]+) ms  (?P<step>statement|parse|bind|execute)(?: [^:]*)?: (?P<sql>.*)", re.DOTALL
)
INSERT_PATTERN = re.compile(r'\s*INSERT\s+INTO\s+(?:"?interview"?\.)?"?session_events"?[\s(]', re.IGNORECASE)


@dataclass(frozen=True)
class LogEntry:
    backend: str
    logged_at: datetime
    duration_ms: float
    step: str
    sql: str


@dataclass
class WriteTimings:
    transaction_ms: list[float] = field(default_factory=list)
    # The sum of the statement durations on the server, without the time between the statements.
    server_ms: list[float] = field(default_factory=list)
    rolled_back: int = 0
    # An insert outside a transaction block. The log does not show the duration of its commit.
    without_transaction: int = 0


@dataclass
class _Transaction:
    begun_at: datetime
    server_ms: float
    inserts: int = 0


def read_log(directory: Path) -> Iterator[LogEntry]:
    """Yield the statements of the Runtime from the JSON logs in the data directory of PostgreSQL."""
    for path in sorted(directory.rglob("log/*.json")):
        with path.open(encoding="utf-8") as lines:
            for line in lines:
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    # The server may be writing the last line now.
                    continue
                if record.get("user") == JOURNAL_ROLE and (entry := _parse(record)) is not None:
                    yield entry


def _parse(record: dict[str, Any]) -> LogEntry | None:
    match = DURATION_PATTERN.match(record.get("message", ""))
    if match is None:
        return None
    return LogEntry(
        backend=record["session_id"],
        # The stack sets log_timezone to UTC, so the zone is always the same and only differences are used.
        logged_at=datetime.fromisoformat(record["timestamp"].removesuffix(" UTC")),
        duration_ms=float(match["ms"]),
        step=match["step"],
        sql=match["sql"],
    )


def measure_writes(entries: Iterable[LogEntry]) -> WriteTimings:
    timings = WriteTimings()
    open_transactions: dict[str, _Transaction] = {}
    for entry in entries:
        command = entry.sql.lstrip().split(maxsplit=1)[0].rstrip(";").upper() if entry.sql.strip() else ""
        # A parsed or bound statement has not run yet.
        runs = entry.step in ("statement", "execute")
        if runs and command in ("BEGIN", "START"):
            begun_at = entry.logged_at - timedelta(milliseconds=entry.duration_ms)
            open_transactions[entry.backend] = _Transaction(begun_at, entry.duration_ms)
            continue

        transaction = open_transactions.get(entry.backend)
        is_insert = runs and INSERT_PATTERN.match(entry.sql) is not None
        if transaction is None:
            timings.without_transaction += is_insert
            continue
        transaction.server_ms += entry.duration_ms
        transaction.inserts += is_insert
        if runs and command in ("COMMIT", "END", "ROLLBACK") and " TO " not in entry.sql.upper():
            del open_transactions[entry.backend]
            if not transaction.inserts:
                continue
            if command == "ROLLBACK":
                timings.rolled_back += 1
            else:
                elapsed = (entry.logged_at - transaction.begun_at).total_seconds() * 1000
                timings.transaction_ms.append(elapsed)
                timings.server_ms.append(transaction.server_ms)
    return timings
