from typing import Any

from shared_models.assessment import AssessmentCompleted as ContractAssessmentCompleted

from src.domain.events.outbound_event import OutboundEvent
from src.infrastructure.mappers.assessment_completed_mapper import AssessmentCompletedMapper

DEFAULT_EXCHANGE = ""
ASSESSMENT_COMPLETED = ContractAssessmentCompleted.__name__


class OutboxMessageRowMapper:
    def __init__(self, completed_queue_name: str) -> None:
        self._completed_queue_name = completed_queue_name

    def to_row(self, event: OutboundEvent) -> dict[str, Any]:
        return {
            "message_id": event.event_id,
            "message_type": ASSESSMENT_COMPLETED,
            "exchange": DEFAULT_EXCHANGE,
            "routing_key": self._completed_queue_name,
            "body": AssessmentCompletedMapper.to_contract(event).model_dump(mode="json"),
        }
