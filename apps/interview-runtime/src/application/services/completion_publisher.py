import logging
from collections.abc import Callable
from datetime import datetime
from uuid import UUID, uuid5

from src.domain.entities.interview_connection import InterviewConnection
from src.domain.events.assessment_completed import AssessmentCompleted
from src.domain.interfaces.messaging.assessment_completed_publisher import IAssessmentCompletedPublisher
from src.domain.interfaces.repositories.completion_outbox_repository import ICompletionOutboxRepository

logger = logging.getLogger(__name__)

COMPLETION_NAMESPACE = UUID("8d7b6c5e-3f2a-4e1b-a9c0-4b5d6e7f8a90")


class CompletionPublisher:
    def __init__(
        self,
        outbox: ICompletionOutboxRepository,
        publisher: IAssessmentCompletedPublisher,
        clock: Callable[[], datetime],
    ) -> None:
        self._outbox = outbox
        self._publisher = publisher
        self._clock = clock

    def build(self, connection: InterviewConnection) -> list[AssessmentCompleted]:
        session_id = connection.session_id
        source_reference = connection.context.source_reference
        if source_reference is None:
            # TEMP(step-5.12): only the old path has a consumer. Sessions of Core get their own events in step 5.4.
            return []
        return [
            AssessmentCompleted(
                event_id=uuid5(COMPLETION_NAMESPACE, f"{session_id}/completed"),
                occurred_at=self._clock(),
                correlation_id=uuid5(COMPLETION_NAMESPACE, str(session_id)),
                session_id=session_id,
                source_reference=source_reference,
                report_reference=f"interview-report:{session_id}",
                report_version=1,
            )
        ]

    # The messages are already in the outbox, so the dispatcher repeats what fails here.
    async def publish(self, messages: list[AssessmentCompleted]) -> None:
        for message in messages:
            try:
                await self._publisher.publish(message)
                await self._outbox.mark_published(message.event_id)
            except Exception:
                logger.exception("Publishing AssessmentCompleted failed for session %s", message.session_id)

    async def republish(self, connection: InterviewConnection) -> None:
        # Needed only for MongoDB, which can lose the message in a crash after SessionCompleted. Step 4.5 removes it.
        messages = self.build(connection)
        try:
            for message in messages:
                await self._outbox.enqueue(message)
        except Exception:
            logger.exception("Storing AssessmentCompleted failed for session %s", connection.session_id)
            return
        await self.publish(messages)
