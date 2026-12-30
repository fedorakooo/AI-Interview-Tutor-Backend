import asyncio
import logging

from src.domain.events.model_usage_recorded import ModelUsageRecorded
from src.domain.interfaces.messaging.model_usage_sink import IModelUsageSink
from src.domain.interfaces.repositories.event_outbox_repository import IEventOutboxRepository
from src.domain.interfaces.repositories.pending_model_usage import IPendingModelUsage

logger = logging.getLogger(__name__)

BATCH_SIZE = 100
RETRY_SECONDS = 5.0


# The usage has its own transaction without the epoch of the connection, so it stays when the turn is cancelled or its
# writes are refused after a takeover.
class ModelUsageWriter(IModelUsageSink):
    def __init__(self, outbox: IEventOutboxRepository, pending: IPendingModelUsage) -> None:
        self._outbox = outbox
        self._pending = pending
        self._waiting: list[ModelUsageRecorded] = []
        self._added = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

    def add(self, event: ModelUsageRecorded) -> None:
        self._waiting.append(event)
        self._added.set()

    async def flush(self) -> None:
        """Commit this process's waiting events to the outbox."""
        while batch := self._waiting[:BATCH_SIZE]:
            # A batch that fails or is interrupted stays in the list. The outbox ignores what it already has.
            await self._outbox.add(batch)
            del self._waiting[: len(batch)]

    async def recover(self) -> None:
        """Replay usage saved during an outage, even when no new calls arrive."""
        while batch := await self._pending.read(BATCH_SIZE):
            # Other instances and interrupted replays can write the same ids. The outbox deduplicates them.
            await self._outbox.add(batch)
            await self._pending.remove(batch)

    def start(self) -> None:
        """Begin flushing calls as they arrive."""
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        """Drain the writer, keeping uncommitted calls for another instance if necessary."""
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
        try:
            await self.flush()
        except Exception:
            logger.warning("Deferring the usage of %s model calls until recovery", len(self._waiting))
            while batch := self._waiting[:BATCH_SIZE]:
                await self._pending.save(batch)
                del self._waiting[: len(batch)]

    async def _run(self) -> None:
        while True:
            await self._added.wait()
            self._added.clear()
            try:
                await self.flush()
            except Exception:
                logger.warning("Storing the usage of %s model calls failed", len(self._waiting))
                await asyncio.sleep(RETRY_SECONDS)
                self._added.set()
