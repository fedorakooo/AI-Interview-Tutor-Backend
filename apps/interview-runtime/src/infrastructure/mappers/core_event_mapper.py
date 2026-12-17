from typing import Any

from shared_models.messaging import interview_events as contract
from shared_models.messaging.envelope import EventEnvelope

from src.domain.events.core_event import CoreEvent
from src.domain.events.interview_abandoned import InterviewAbandoned
from src.domain.events.interview_completed import InterviewCompleted
from src.domain.events.interview_failed import InterviewFailed
from src.domain.events.interview_started import InterviewStarted


class CoreEventMapper:
    @staticmethod
    def to_contract(event: CoreEvent) -> EventEnvelope[Any]:
        base: dict[str, Any] = {
            "event_id": event.event_id,
            "occurred_at": event.occurred_at,
            "correlation_id": event.correlation_id,
            "workspace_id": event.workspace_id,
        }
        session_id = event.session_id
        if isinstance(event, InterviewStarted):
            return contract.InterviewStarted(**base, payload=contract.InterviewStartedPayload(session_id=session_id))
        if isinstance(event, InterviewCompleted):
            return contract.InterviewCompleted(
                **base,
                payload=contract.InterviewCompletedPayload(session_id=session_id, has_answers=event.has_answers),
            )
        if isinstance(event, InterviewAbandoned):
            return contract.InterviewAbandoned(
                **base, payload=contract.InterviewAbandonedPayload(session_id=session_id)
            )
        if isinstance(event, InterviewFailed):
            return contract.InterviewFailed(
                **base, payload=contract.InterviewFailedPayload(session_id=session_id, error_code=event.error_code)
            )
        return contract.ModelUsageRecorded(
            **base,
            payload=contract.ModelUsageRecordedPayload(
                session_id=session_id,
                agent=event.agent,
                provider=event.provider,
                model=event.model,
                input_tokens=event.input_tokens,
                output_tokens=event.output_tokens,
            ),
        )
