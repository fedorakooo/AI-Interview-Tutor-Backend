import asyncio
import logging
import signal
from collections.abc import Awaitable, Callable, Coroutine, Iterator
from contextlib import ExitStack, contextmanager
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


@contextmanager
def shutdown_signal() -> Iterator[asyncio.Future[None]]:
    """Listen until worker cleanup finishes, including repeated stop signals."""
    loop = asyncio.get_running_loop()
    stopped: asyncio.Future[None] = loop.create_future()

    def request_stop() -> None:
        if not stopped.done():
            stopped.set_result(None)

    with ExitStack() as handlers:
        for name in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(name, request_stop)
            except NotImplementedError:
                # On Windows asyncio.run handles Ctrl+C by cancelling main.
                break
            handlers.callback(loop.remove_signal_handler, name)
        yield stopped


async def run_consumers(*consumers: Callable[[], Coroutine[Any, Any, None]]) -> None:
    """Stop all subscriptions together and join them before the worker closes its publisher."""
    with shutdown_signal() as stopped:
        async with asyncio.TaskGroup() as group:
            tasks = [group.create_task(consume()) for consume in consumers]
            await asyncio.wait([stopped, *tasks], return_when=asyncio.FIRST_COMPLETED)
            if not stopped.done():
                raise RuntimeError("Consumer exited unexpectedly")
            for task in tasks:
                task.cancel()
