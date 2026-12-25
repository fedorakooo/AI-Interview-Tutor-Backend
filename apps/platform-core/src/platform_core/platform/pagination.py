import base64
import binascii
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID


class InvalidCursorError(Exception):
    pass


@dataclass(frozen=True)
class Cursor:
    """The last row of a page. Rows that appear later are newer, so they never move the next page."""

    created_at: datetime
    id: UUID

    def encode(self) -> str:
        return base64.urlsafe_b64encode(f"{self.created_at.isoformat()}|{self.id}".encode()).decode()

    @classmethod
    def decode(cls, value: str) -> "Cursor":
        try:
            created_at, _, row_id = base64.urlsafe_b64decode(value.encode("ascii")).decode("ascii").partition("|")
            moment = datetime.fromisoformat(created_at)
            if moment.tzinfo is None:
                raise InvalidCursorError()
            return cls(moment.astimezone(UTC), UUID(row_id))
        except (ValueError, OverflowError, binascii.Error):
            raise InvalidCursorError() from None
