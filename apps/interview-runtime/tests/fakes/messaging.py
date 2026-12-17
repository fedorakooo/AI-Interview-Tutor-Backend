from src.domain.events.assessment_completed import AssessmentCompleted
from src.domain.interfaces.messaging.assessment_completed_publisher import IAssessmentCompletedPublisher
from src.domain.interfaces.messaging.event_publisher import IEventPublisher
from src.domain.value_objects.outbox_message import OutboxMessage


class RecordingPublisher(IAssessmentCompletedPublisher):
    def __init__(self) -> None:
        self.events: list[AssessmentCompleted] = []
        self.fail = False

    async def publish(self, event: AssessmentCompleted) -> None:
        if self.fail:
            raise ConnectionError("broker down")
        self.events.append(event)

    async def close(self) -> None:
        return None


class RecordingEventPublisher(IEventPublisher):
    def __init__(self) -> None:
        self.messages: list[OutboxMessage] = []
        self.is_down = False
        # The types of events that no queue receives.
        self.unroutable: set[str] = set()

    async def open(self) -> None:
        if self.is_down:
            raise ConnectionError("broker down")

    async def publish(self, message: OutboxMessage) -> None:
        if message.event_type in self.unroutable:
            raise RuntimeError("message returned")
        self.messages.append(message)

    async def close(self) -> None:
        return None
