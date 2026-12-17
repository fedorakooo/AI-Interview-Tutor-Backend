from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class ReplyFailures:
    """The failed attempts to write one reply, since the last reply that succeeded."""

    count: int
    since: datetime
