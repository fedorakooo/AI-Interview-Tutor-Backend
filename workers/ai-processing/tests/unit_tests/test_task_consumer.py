import asyncio
from collections.abc import AsyncIterator
from unittest.mock import AsyncMock, MagicMock

import pytest
from pydantic import BaseModel
from src.adapters import task_consumer
from src.config import RabbitMQSettings


async def test_disconnect_cancels_unfinished_work(monkeypatch: pytest.MonkeyPatch) -> None:
    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def handle(task: BaseModel, *, is_last_attempt: bool) -> None:
        started.set()
        try:
            await asyncio.Future()
        finally:
            cancelled.set()

    async def messages() -> AsyncIterator[MagicMock]:
        yield MagicMock(body=b"{}", headers={})
        await started.wait()

    class Task(BaseModel):
        pass

    consumer = task_consumer.TaskConsumer(RabbitMQSettings(), "test", Task, handle)
    monkeypatch.setattr(task_consumer, "connect", AsyncMock(return_value=MagicMock()))
    queue = MagicMock()
    queue.iterator.return_value.__aenter__.return_value = messages()
    monkeypatch.setattr(consumer._retry_policy, "declare", AsyncMock(return_value=queue))
    async with asyncio.timeout(1):
        await consumer._consume()
    assert cancelled.is_set()
