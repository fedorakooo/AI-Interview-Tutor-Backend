from collections.abc import Callable
from datetime import UTC, datetime

# A rule that depends on time receives the clock, so a test can move it across a boundary.
type Clock = Callable[[], datetime]


def utc_now() -> datetime:
    return datetime.now(UTC)
