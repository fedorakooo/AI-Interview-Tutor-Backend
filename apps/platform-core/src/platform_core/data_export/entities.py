from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Final
from uuid import UUID

EXPORT_LIFETIME: Final = timedelta(days=1)
LINK_LIFETIME: Final = timedelta(minutes=5)
# A repeat waits for this time, so it also is the longest time that one build may take.
RETRY_DELAY: Final = timedelta(minutes=5)
MAX_ATTEMPTS: Final = 36


class ExportStatus(StrEnum):
    PENDING = "pending"
    READY = "ready"
    FAILED = "failed"


@dataclass(kw_only=True)
class DataExport:
    """A copy of the personal data of one person. A new request replaces the old copy."""

    id: UUID
    user_id: UUID
    object_key: str
    requested_at: datetime
    status: ExportStatus = ExportStatus.PENDING
    attempts: int = 0
    next_attempt_at: datetime | None = None
    expires_at: datetime | None = None
    token_hash: str | None = None
    link_expires_at: datetime | None = None

    def begin(self, now: datetime) -> bool:
        """Plan the next attempt before this one, so a crash only delays the export. Return False after the last."""
        if self.attempts >= MAX_ATTEMPTS:
            self._end(ExportStatus.FAILED, now)
            return False
        self.attempts += 1
        self.next_attempt_at = now + RETRY_DELAY
        return True

    def complete(self, now: datetime) -> None:
        self._end(ExportStatus.READY, now)

    def is_ready(self, now: datetime) -> bool:
        return self.status == ExportStatus.READY and self.expires_at is not None and now < self.expires_at

    def set_link(self, token_hash: str, now: datetime) -> datetime:
        """The new link replaces the old one. Return the end of its life."""
        self.token_hash, self.link_expires_at = token_hash, now + LINK_LIFETIME
        return self.link_expires_at

    def is_link_valid(self, now: datetime) -> bool:
        return self.is_ready(now) and self.link_expires_at is not None and now < self.link_expires_at

    def _end(self, status: ExportStatus, now: datetime) -> None:
        self.status, self.next_attempt_at, self.expires_at = status, None, now + EXPORT_LIFETIME
