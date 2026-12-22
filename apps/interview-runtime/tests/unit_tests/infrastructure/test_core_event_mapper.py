from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest
from shared_models.messaging import interview_events as contract
from shared_models.messaging.envelope import EventEnvelope
from src.domain.events.core_event import CoreEvent
from src.domain.events.interview_abandoned import InterviewAbandoned
from src.domain.events.interview_completed import InterviewCompleted
from src.domain.events.interview_failed import InterviewFailed
from src.domain.events.interview_started import InterviewStarted
from src.domain.events.model_usage_recorded import ModelUsageRecorded
from src.infrastructure.mappers.outbox_message_row_mapper import OutboxMessageRowMapper

BASE: dict[str, Any] = {
    "event_id": uuid4(),
    "occurred_at": datetime(2026, 11, 3, tzinfo=UTC),
    "correlation_id": uuid4(),
    "workspace_id": uuid4(),
    "session_id": uuid4(),
}
USAGE: dict[str, Any] = {
    "agent": "interviewer",
    "provider": "openai",
    "model": "gpt-4o-mini",
    "input_tokens": 5,
    "output_tokens": None,
}


@pytest.mark.parametrize(
    ("event", "envelope", "payload"),
    [
        (InterviewStarted(**BASE), contract.InterviewStarted, {}),
        (InterviewCompleted(**BASE, has_answers=False), contract.InterviewCompleted, {"has_answers": False}),
        (InterviewAbandoned(**BASE), contract.InterviewAbandoned, {}),
        (InterviewFailed(**BASE, error_code="x"), contract.InterviewFailed, {"error_code": "x"}),
        (ModelUsageRecorded(**BASE, **USAGE), contract.ModelUsageRecorded, USAGE),
    ],
    ids=lambda value: type(value).__name__,
)
def test_event_is_stored_as_the_message_that_core_reads(
    event: CoreEvent, envelope: type[EventEnvelope[Any]], payload: dict
) -> None:
    row = OutboxMessageRowMapper("assessment-completed").to_row(event)

    message = envelope.model_validate(row["body"])
    assert row["message_id"] == message.event_id == event.event_id
    assert row["exchange"] == "platform.events"
    assert row["routing_key"] == row["message_type"] == message.event_type
    assert (message.occurred_at, message.correlation_id) == (event.occurred_at, event.correlation_id)
    assert message.workspace_id == event.workspace_id
    assert message.payload.model_dump() == {"session_id": event.session_id, **payload}
