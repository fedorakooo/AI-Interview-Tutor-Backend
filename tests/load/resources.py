import re
import threading
import time
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Self

from test_database_roles import run

SAMPLE_SECONDS = 5.0
ALL_ROLES = "all roles"
CONNECTIONS_QUERY = (
    "SELECT usename, count(*) AS connections FROM pg_stat_activity"
    " WHERE datname = current_database() AND pid <> pg_backend_pid() AND usename IS NOT NULL GROUP BY usename"
)
MEMORY_PATTERN = re.compile(r"([\d.]+)(B|KiB|MiB|GiB|TiB)\b")
MEBIBYTES = {"B": 1 / 2**20, "KiB": 1 / 2**10, "MiB": 1.0, "GiB": 2.0**10, "TiB": 2.0**20}


@dataclass(frozen=True)
class Sample:
    at: float
    value: float


Series = dict[str, list[Sample]]


class ConnectionSampler:
    """Counts the database connections of every role in the background."""

    def __init__(self) -> None:
        self.series: Series = defaultdict(list)
        self.errors: list[str] = []
        self._stopped = threading.Event()
        self._thread = threading.Thread(target=self._sample, name="connections", daemon=True)

    def __enter__(self) -> Self:
        self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._stopped.set()
        self._thread.join()

    def _sample(self) -> None:
        while not self._stopped.wait(SAMPLE_SECONDS):
            now = time.time()
            try:
                counts = {row["usename"]: row["connections"] for row in run("core_app", CONNECTIONS_QUERY)}
            except Exception as exc:
                self.errors.append(f"{type(exc).__name__}: {exc}")
                continue
            counts[ALL_ROLES] = sum(counts.values())
            # A role that has closed all its connections is a zero and not a gap.
            for role in self.series.keys() | counts.keys():
                self.series[role].append(Sample(now, counts.get(role, 0)))


def read_memory(path: Path) -> Series:
    """Read the lines "epoch|container|used / limit|cpu" that run_load.sh collects with docker stats, in MiB."""
    series: Series = defaultdict(list)
    for line in path.read_text(encoding="utf-8").splitlines():
        fields = line.split("|")
        if len(fields) != 4 or (match := MEMORY_PATTERN.match(fields[2])) is None:
            continue
        name = re.sub(r"^ait-load-(.+)-\d+$", r"\1", fields[1])
        series[name].append(Sample(float(fields[0]), float(match[1]) * MEBIBYTES[match[2]]))
    return dict(series)
