import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable

from shared_models.messaging.delayed_retry import describe_error

logger = logging.getLogger(__name__)


class BackgroundTask:
    """Repeats a step until it is stopped. A failure never ends the task, it only delays the next step."""

    def __init__(
        self,
        name: str,
        step: Callable[[], Awaitable[bool]],
        interval_seconds: float,
        max_failure_delay_seconds: float = 10.0,
    ) -> None:
        """``step`` returns True when it should run again without a pause."""
        self._name = name
        self._step = step
        self._interval_seconds = interval_seconds
        self._max_failure_delay_seconds = max_failure_delay_seconds
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name=self._name)

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    async def _run(self) -> None:
        failures = 0
        while True:
            try:
                delay = 0.0 if await self._step() else self._interval_seconds
                failures = 0
            except Exception as error:
                failures += 1
                delay = min(2.0 ** min(failures - 1, 10), self._max_failure_delay_seconds)
                # The location of the first failure is enough while, for example, the broker is down.
                details = describe_error(error) if failures == 1 else type(error).__name__
                logger.warning("Background task failed name=%s failures=%s error=%s", self._name, failures, details)
            await asyncio.sleep(delay)
