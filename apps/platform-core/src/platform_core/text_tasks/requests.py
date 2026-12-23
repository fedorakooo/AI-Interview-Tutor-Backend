from uuid import UUID, uuid5

from shared_models.messaging.text_events import TextRequested

from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.platform.messaging.outbox import SqlAlchemyOutbox
from platform_core.text_tasks.interfaces import ITextTasks


class TextTasks(ITextTasks):
    def __init__(self, queue: str) -> None:
        self._queue = queue

    async def request(self, task_id: UUID, uow: SqlAlchemyUnitOfWork, *, attempt: int = 1) -> None:
        """The outbox drops a repeated id, so every attempt has its own one."""
        message_id = uuid5(task_id, f"text:{attempt}")
        await SqlAlchemyOutbox(uow.session).add_task(self._queue, TextRequested(task_id=task_id), message_id)
