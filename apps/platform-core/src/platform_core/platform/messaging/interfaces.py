from abc import ABC, abstractmethod
from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel
from shared_models.messaging.envelope import EventEnvelope


class IOutbox(ABC):
    """Stores messages in the current transaction. They are published after it commits, at least once.

    Adding the same message id for the same destination again has no effect.
    """

    @abstractmethod
    async def add_event(self, event: EventEnvelope[Any]) -> None:
        """Publish an event to every consumer that is subscribed to its type."""

    @abstractmethod
    async def add_task(
        self, queue: str, task: BaseModel, message_id: UUID, *, secret_expires_at: datetime | None = None
    ) -> None:
        """Send a task to the queue of one worker.

        A task with a secret or personal data needs ``secret_expires_at``. Its body is erased after the publication. A
        task that could not be published until this moment is deleted.
        """
