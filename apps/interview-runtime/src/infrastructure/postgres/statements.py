from collections.abc import Sequence

from sqlalchemy.dialects.postgresql import Insert, insert

from src.domain.events.core_event import CoreEvent
from src.infrastructure.mappers.outbox_message_row_mapper import OutboxMessageRowMapper
from src.infrastructure.postgres.json_document import replace_zero_characters
from src.infrastructure.postgres.tables import outbox_messages


def insert_messages(events: Sequence[CoreEvent]) -> Insert:
    rows = [OutboxMessageRowMapper.to_row(event) for event in events]
    return (
        insert(outbox_messages)
        .values([{**row, "body": replace_zero_characters(row["body"])} for row in rows])
        .on_conflict_do_nothing(constraint="uq_outbox_messages_destination_message")
    )
