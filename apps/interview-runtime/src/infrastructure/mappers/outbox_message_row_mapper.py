from typing import Any

from src.domain.events.core_event import CoreEvent
from src.infrastructure.mappers.core_event_mapper import CoreEventMapper

EVENTS_EXCHANGE = "platform.events"


class OutboxMessageRowMapper:
    @staticmethod
    def to_row(event: CoreEvent) -> dict[str, Any]:
        envelope = CoreEventMapper.to_contract(event)
        return {
            "message_id": event.event_id,
            "message_type": envelope.event_type,
            "exchange": EVENTS_EXCHANGE,
            "routing_key": envelope.event_type,
            "body": envelope.model_dump(mode="json"),
        }
