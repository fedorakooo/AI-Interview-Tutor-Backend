import asyncio
import logging

from src.domain.events.model_usage_recorded import ModelUsageRecorded
from src.domain.interfaces.messaging.model_usage_sink import IModelUsageSink
from src.domain.interfaces.repositories.event_outbox_repository import IEventOutboxRepository

logger = logging.getLogger(__name__)

BATCH_SIZE = 100
RETRY_SECONDS = 5.0


# The usage has its own transaction without the epoch of the connection, so it stays when the turn is cancelled or its
# writes are refused after a takeover. Only a process that dies before the next write loses what is in the memory.
class ModelUsageWriter(IModelUsageSink):
    def __init__(self, outbox: IEventOutboxRepository) -> None:
        self._outbox = outbox
        self._waiting: list[ModelUsageRecorded] = []
        self._added = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

    def add(self, event: ModelUsageRecorded) -> None:
        self._waiting.append(event)
        self._added.set()

    async def flush(self) -> None:
        while batch := self._waiting[:BATCH_SIZE]:
            # A batch that fails or is interrupted stays in the list. The outbox ignores what it already has.
            await self._outbox.add(batch)
            del self._waiting[: len(batch)]

    def start(self) -> None:
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
        try:
            await self.flush()
        except Exception:
            logger.exception("The usage of %s model calls is lost", len(self._waiting))

    async def _run(self) -> None:
        while True:
            await self._added.wait()
            self._added.clear()
            try:
                await self.flush()
            except Exception:
                logger.exception("Storing the usage of %s model calls failed", len(self._waiting))
                await asyncio.sleep(RETRY_SECONDS)
                self._added.set()
