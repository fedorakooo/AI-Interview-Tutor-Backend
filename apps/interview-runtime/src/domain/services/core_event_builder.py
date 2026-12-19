from datetime import datetime
from typing import Any
from uuid import UUID, uuid5

from src.domain.events.core_event import CoreEvent
from src.domain.events.interview_abandoned import InterviewAbandoned
from src.domain.events.interview_completed import InterviewCompleted
from src.domain.events.interview_failed import InterviewFailed
from src.domain.events.interview_started import InterviewStarted
from src.domain.value_objects.interview_context import InterviewContext

CORE_EVENT_NAMESPACE = UUID("f0a4c1de-6b8e-4a53-9d17-3c2b5e7f9a61")


# Every event of a session has one possible id, so a repeated one is stored and handled once. The old path gets none.
class CoreEventBuilder:
    @staticmethod
    def correlation_id(session_id: UUID) -> UUID:
        return uuid5(CORE_EVENT_NAMESPACE, str(session_id))

    @staticmethod
    def started(context: InterviewContext, at: datetime) -> list[CoreEvent]:
        base = CoreEventBuilder._base(context, "started", at)
        return [InterviewStarted(**base)] if base else []

    @staticmethod
    def completed(context: InterviewContext, at: datetime, *, has_answers: bool) -> list[CoreEvent]:
        base = CoreEventBuilder._base(context, "completed", at)
        return [InterviewCompleted(**base, has_answers=has_answers)] if base else []

    @staticmethod
    def abandoned(context: InterviewContext, at: datetime) -> list[CoreEvent]:
        base = CoreEventBuilder._base(context, "abandoned", at)
        return [InterviewAbandoned(**base)] if base else []

    @staticmethod
    def failed(context: InterviewContext, at: datetime, error_code: str) -> list[CoreEvent]:
        base = CoreEventBuilder._base(context, "failed", at)
        return [InterviewFailed(**base, error_code=error_code)] if base else []

    @staticmethod
    def _base(context: InterviewContext, name: str, at: datetime) -> dict[str, Any] | None:
        if context.workspace_id is None:
            return None
        return {
            "event_id": uuid5(CORE_EVENT_NAMESPACE, f"{context.session_id}/{name}"),
            "occurred_at": at,
            "correlation_id": CoreEventBuilder.correlation_id(context.session_id),
            "workspace_id": context.workspace_id,
            "session_id": context.session_id,
        }
