from typing import Any

from shared_models.assessment import AssessmentCompleted as ContractAssessmentCompleted

from src.domain.events.assessment_completed import AssessmentCompleted
from src.domain.events.outbound_event import OutboundEvent
from src.infrastructure.mappers.assessment_completed_mapper import AssessmentCompletedMapper
from src.infrastructure.mappers.core_event_mapper import CoreEventMapper

DEFAULT_EXCHANGE = ""
EVENTS_EXCHANGE = "platform.events"
ASSESSMENT_COMPLETED = ContractAssessmentCompleted.__name__


class OutboxMessageRowMapper:
    def __init__(self, completed_queue_name: str) -> None:
        self._completed_queue_name = completed_queue_name

    def to_row(self, event: OutboundEvent) -> dict[str, Any]:
        if not isinstance(event, AssessmentCompleted):
            envelope = CoreEventMapper.to_contract(event)
            return {
                "message_id": event.event_id,
                "message_type": envelope.event_type,
                "exchange": EVENTS_EXCHANGE,
                "routing_key": envelope.event_type,
                "body": envelope.model_dump(mode="json"),
            }
        return {
            "message_id": event.event_id,
            "message_type": ASSESSMENT_COMPLETED,
            "exchange": DEFAULT_EXCHANGE,
            "routing_key": self._completed_queue_name,
            "body": AssessmentCompletedMapper.to_contract(event).model_dump(mode="json"),
        }
