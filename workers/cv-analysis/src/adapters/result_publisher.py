from functools import partial

from contracts.messaging.worker_publisher import EVENTS_EXCHANGE, WorkerEventPublisher

from src.adapters.broker import connect
from src.application.interfaces import IResultPublisher
from src.config import RabbitMQSettings

__all__ = ["EVENTS_EXCHANGE", "EventPublisher"]


class EventPublisher(WorkerEventPublisher, IResultPublisher):
    def __init__(self, settings: RabbitMQSettings, confirm_timeout_seconds: float = 10.0) -> None:
        super().__init__(partial(connect, settings), confirm_timeout_seconds)
