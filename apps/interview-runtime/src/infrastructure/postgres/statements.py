from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import Insert, insert
from sqlalchemy.ext.asyncio import AsyncConnection

from src.domain.events.outbound_event import OutboundEvent
from src.infrastructure.mappers.outbox_message_row_mapper import OutboxMessageRowMapper
from src.infrastructure.postgres.json_document import storable
from src.infrastructure.postgres.tables import outbox_messages, sessions


def insert_messages(mapper: OutboxMessageRowMapper, events: Sequence[OutboundEvent]) -> Insert:
    rows = [mapper.to_row(event) for event in events]
    return (
        insert(outbox_messages)
        .values([{**row, "body": storable(row["body"])} for row in rows])
        .on_conflict_do_nothing(constraint="uq_outbox_messages_destination_message")
    )


async def is_erased(connection: AsyncConnection, session_id: UUID) -> bool:
    # A standalone report write also needs a row to lock against a concurrent erasure.
    await connection.execute(insert(sessions).values(session_id=session_id).on_conflict_do_nothing())
    # The shared lock makes an erasure wait for the write of the caller, so that it deletes that write too.
    query = select(sessions.c.erased_at).where(sessions.c.session_id == session_id).with_for_update(read=True)
    return await connection.scalar(query) is not None
