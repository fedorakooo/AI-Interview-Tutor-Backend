from datetime import UTC, datetime
from uuid import UUID

import pytest
from pydantic import BaseModel, ValidationError
from shared_models.messaging.envelope import EventEnvelope


class InterviewCompleted(BaseModel):
    session_id: UUID


SAVED_EVENT = """{
    "event_id": "5f0c7f0e-58a5-4c9e-8f0a-1c1b7a3d2e4f",
    "event_type": "interview.completed",
    "schema_version": 1,
    "occurred_at": "2026-12-16T10:00:00Z",
    "correlation_id": "7a6b5c4d-3e2f-4a1b-9c8d-7e6f5a4b3c2d",
    "workspace_id": null,
    "payload": {"session_id": "0b1c2d3e-4f5a-4b6c-8d7e-9f0a1b2c3d4e"},
    "field_of_a_later_version": true
}"""


def envelope(**changes: object) -> EventEnvelope[InterviewCompleted]:
    values = {"event_type": "interview.completed", "payload": {"session_id": UUID(int=1)}} | changes
    return EventEnvelope[InterviewCompleted].model_validate(values)


def test_reads_a_saved_event() -> None:
    event = EventEnvelope[InterviewCompleted].model_validate_json(SAVED_EVENT)
    assert event.occurred_at == datetime(2026, 12, 16, 10, tzinfo=UTC)
    assert event.payload.session_id == UUID("0b1c2d3e-4f5a-4b6c-8d7e-9f0a1b2c3d4e")


def test_json_round_trip() -> None:
    event = envelope(workspace_id=UUID(int=2))
    assert EventEnvelope[InterviewCompleted].model_validate_json(event.model_dump_json()) == event


def test_every_event_gets_its_own_id() -> None:
    assert envelope().event_id != envelope().event_id


@pytest.mark.parametrize(
    "changes",
    [
        {"event_type": "completed"},
        {"event_type": "interview.*"},
        {"event_type": "Interview.Completed"},
        {"schema_version": 0},
        {"occurred_at": "2026-12-16T10:00:00"},
        {"payload": {}},
    ],
)
def test_rejects_an_invalid_event(changes: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        envelope(**changes)
