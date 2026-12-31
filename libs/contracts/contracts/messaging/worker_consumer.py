import asyncio
import logging
from collections.abc import Awaitable, Callable, Coroutine
from typing import Any

from aio_pika.abc import AbstractIncomingMessage, AbstractQueue

from contracts.messaging.delayed_retry import describe_error

logger = logging.getLogger(__name__)


async def reconnect(queue_name: str, consume: Callable[[], Awaitable[None]]) -> None:
    """Retry both failed connections and subscriptions that end without raising."""
    loop = asyncio.get_running_loop()
    delay = 1
    while True:
        started = loop.time()
        try:
            await consume()
        except Exception as error:
            details = describe_error(error) if delay == 1 else type(error).__name__
            logger.warning("Consumer failed queue=%s error=%s", queue_name, details)
        else:
            logger.warning("Consumer lost its connection queue=%s", queue_name)
        if loop.time() - started >= 10:
            delay = 1
        await asyncio.sleep(delay)
        delay = min(delay * 2, 10)


async def consume_parallel(
    queue: AbstractQueue, process: Callable[[AbstractIncomingMessage], Coroutine[Any, Any, None]]
) -> None:
    """Cancel work tied to a lost channel before accepting redeliveries."""
    active: set[asyncio.Task[None]] = set()
    async with queue.iterator() as messages, asyncio.TaskGroup() as tasks:
        async for message in messages:
            task = tasks.create_task(process(message))
            active.add(task)
            task.add_done_callback(active.discard)
        # A closed channel can end iteration normally. TaskGroup would wait for stale jobs.
        for task in active:
            task.cancel()
