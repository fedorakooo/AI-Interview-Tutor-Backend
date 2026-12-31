import asyncio
import signal
from collections.abc import Callable
from contextlib import nullcontext
from unittest.mock import AsyncMock, MagicMock

import pytest
from src import main as worker


@pytest.mark.parametrize("reason", ["signal", "cancel", "failure", "exit"])
async def test_all_consumers_stop_before_publisher_close(monkeypatch: pytest.MonkeyPatch, reason: str) -> None:
    loop = asyncio.get_running_loop()
    signals: dict[signal.Signals, Callable[[], None]] = {}
    monkeypatch.setattr(loop, "add_signal_handler", signals.__setitem__)
    monkeypatch.setattr(loop, "remove_signal_handler", signals.pop)
    monkeypatch.setattr(worker, "AiModels", MagicMock())
    monkeypatch.setattr(worker, "create_client", lambda settings: nullcontext())
    ready = asyncio.Event()
    active = set()
    closed = []

    async def consume(self: worker.TaskConsumer) -> None:
        active.add(self)
        try:
            if len(active) == 4:
                ready.set()
                if reason == "failure":
                    raise RuntimeError("consumer failed")
                if reason == "exit":
                    return
            await asyncio.Event().wait()
        finally:
            active.remove(self)

    async def close() -> None:
        closed.append(len(active))

    monkeypatch.setattr(worker.TaskConsumer, "run", consume)
    monkeypatch.setattr(worker.EventPublisher, "close", AsyncMock(side_effect=close))
    async with asyncio.timeout(3):
        task = asyncio.create_task(worker.main(MagicMock()))
        await ready.wait()
        if reason == "signal":
            signals[signal.SIGTERM]()
            signals[signal.SIGINT]()
            await task
        elif reason == "cancel":
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            with pytest.raises((RuntimeError, ExceptionGroup)):
                await task
    assert closed == [0]
    assert not signals
