import asyncio
import logging
from collections.abc import Awaitable, Callable

logger = logging.getLogger(__name__)

MAX_DELAY_SECONDS = 60.0


class PeriodicTask:
    def __init__(self, name: str, step: Callable[[], Awaitable[object]], interval_seconds: float) -> None:
        self._name = name
        self._step = step
        self._interval_seconds = interval_seconds
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    async def _run(self) -> None:
        delay = self._interval_seconds
        while True:
            try:
                await self._step()
                delay = self._interval_seconds
            except Exception:
                # An outage must not fill the log, so every next failure waits longer.
                delay = max(min(delay * 2, MAX_DELAY_SECONDS), self._interval_seconds)
                logger.exception("Background task failed: %s", self._name)
            await asyncio.sleep(delay)
