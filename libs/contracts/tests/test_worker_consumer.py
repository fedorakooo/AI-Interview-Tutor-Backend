import asyncio
from unittest.mock import AsyncMock

import pytest
from contracts.messaging.worker_consumer import reconnect


async def test_quick_disconnects_and_errors_back_off_until_cancelled(monkeypatch: pytest.MonkeyPatch) -> None:
    delays = []

    async def sleep(delay: float) -> None:
        delays.append(delay)
        if len(delays) == 6:
            raise asyncio.CancelledError

    monkeypatch.setattr(asyncio, "sleep", sleep)
    consume = AsyncMock(side_effect=[None, ConnectionError, None, TimeoutError, None, None])
    with pytest.raises(asyncio.CancelledError):
        await reconnect("test", consume)
    assert delays == [1, 2, 4, 8, 10, 10]
    assert consume.await_count == 6


async def test_consumer_cancellation_never_reconnects() -> None:
    consume = AsyncMock(side_effect=asyncio.CancelledError)
    with pytest.raises(asyncio.CancelledError):
        await reconnect("test", consume)
    consume.assert_awaited_once()
