from abc import ABC, abstractmethod
from uuid import UUID

from shared_models.messaging.text_events import TextTaskInput

from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork


class ITextTasks(ABC):
    """Asks AI Processing Worker for a text. The worker repeats a failed task itself for about 8 minutes.

    The result is the event ``text_task.completed`` or ``text_task.failed``. The module that asked subscribes to both,
    skips the tasks that it does not know, and checks a text before anybody sees it. Core records the cost of the model
    for the workspace, and no interview is charged.
    """

    @abstractmethod
    async def request(self, task_id: UUID, uow: SqlAlchemyUnitOfWork, *, attempt: int = 1) -> None:
        """Send the task in the transaction of the caller. The same attempt of a task is sent only once."""


class ITextTaskSource(ABC):
    """Gives the worker the instructions and the data of a task. An extension registers it as a dependency."""

    @abstractmethod
    async def get_input(self, task_id: UUID) -> TextTaskInput | None:
        """Return None when nobody needs the text any more."""


class NoTextTasks(ITextTaskSource):
    async def get_input(self, task_id: UUID) -> TextTaskInput | None:
        return None
