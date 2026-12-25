import base64
from datetime import UTC, datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest

from platform_core.platform.pagination import Cursor, InvalidCursorError

MOMENT = datetime(2026, 12, 23, 10, 0, 0, 123456, tzinfo=UTC)


def test_cursor_keeps_the_microseconds_and_the_moment() -> None:
    cursor = Cursor(MOMENT.astimezone(timezone(timedelta(hours=3))), uuid4())

    assert Cursor.decode(cursor.encode()) == cursor


@pytest.mark.parametrize(
    "content",
    [
        "",
        "no separator",
        f"not a date|{UUID(int=1)}",
        f"{MOMENT.isoformat()}|not an id",
        f"{MOMENT.replace(tzinfo=None).isoformat()}|{UUID(int=1)}",
        f"0001-01-01T00:00:00+14:00|{UUID(int=1)}",
    ],
)
def test_changed_cursor_is_refused(content: str) -> None:
    with pytest.raises(InvalidCursorError):
        Cursor.decode(base64.urlsafe_b64encode(content.encode()).decode())


@pytest.mark.parametrize("value", ["x", "курсор", "/w=="])
def test_text_that_is_no_cursor_is_refused(value: str) -> None:
    with pytest.raises(InvalidCursorError):
        Cursor.decode(value)
