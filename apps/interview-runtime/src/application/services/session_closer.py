from collections.abc import AsyncGenerator, Callable
from datetime import datetime
from uuid import uuid4

from src.application.dtos.session_output import SessionOutput
from src.application.mappers.session_output_mapper import SessionOutputMapper
from src.application.services.completion_publisher import CompletionPublisher
from src.domain.entities.interview_connection import InterviewConnection
from src.domain.enums.completion_reason import CompletionReason
from src.domain.events.candidate_message import CandidateMessage
from src.domain.events.interviewer_message import InterviewerMessage
from src.domain.events.session_completed import SessionCompleted
from src.domain.events.session_event import SessionEvent
from src.domain.interfaces.repositories.interview_event_repository import IInterviewEventRepository
from src.domain.services.core_event_builder import CoreEventBuilder


class SessionCloser:
    def __init__(
        self,
        event_repository: IInterviewEventRepository,
        completion_publisher: CompletionPublisher,
        clock: Callable[[], datetime],
    ) -> None:
        self._event_repository = event_repository
        self._completion_publisher = completion_publisher
        self._clock = clock

    async def complete(
        self,
        connection: InterviewConnection,
        events: list[SessionEvent],
        reason: CompletionReason,
        closing: InterviewerMessage | None = None,
    ) -> AsyncGenerator[SessionOutput, None]:
        completed = SessionCompleted(
            event_id=uuid4(),
            session_id=connection.session_id,
            seq=(closing or events[-1]).seq + 1,
            occurred_at=self._clock(),
            reason=reason,
        )
        new_events: list[SessionEvent] = [completed] if closing is None else [closing, completed]
        has_answers = any(isinstance(event, CandidateMessage) for event in events)
        core_events = CoreEventBuilder.completed(connection.context, completed.occurred_at, has_answers=has_answers)
        legacy_messages = self._completion_publisher.build(connection)
        await self._event_repository.append_many(
            connection.session_id, connection.epoch, new_events, [*legacy_messages, *core_events]
        )
        events.extend(new_events)
        if closing is not None:
            yield SessionOutputMapper.message_completed(closing)
        yield SessionOutputMapper.session_finished(completed)
        await self._completion_publisher.publish(legacy_messages)
