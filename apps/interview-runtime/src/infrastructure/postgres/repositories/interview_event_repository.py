from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import Executable, Select, func, select, update
from sqlalchemy.dialects.postgresql import Insert, insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from src.domain.events.candidate_message import CandidateMessage
from src.domain.events.interviewer_message import InterviewerMessage
from src.domain.events.outbound_event import OutboundEvent
from src.domain.events.session_abandoned import SessionAbandoned
from src.domain.events.session_completed import SessionCompleted
from src.domain.events.session_event import SessionEvent
from src.domain.events.session_failed import SessionFailed
from src.domain.events.session_started import SessionStarted
from src.domain.exceptions.session_errors import (
    EventSeqConflictError,
    SessionErasedError,
    SessionError,
    SessionReplacedError,
)
from src.domain.interfaces.repositories.interview_event_repository import IInterviewEventRepository
from src.infrastructure.mappers.outbox_message_row_mapper import OutboxMessageRowMapper
from src.infrastructure.mappers.session_event_row_mapper import SessionEventRowMapper
from src.infrastructure.postgres.errors import is_unique_violation, storage_errors
from src.infrastructure.postgres.json_document import storable
from src.infrastructure.postgres.statements import insert_messages
from src.infrastructure.postgres.tables import session_events, sessions


class InterviewEventRepository(IInterviewEventRepository):
    def __init__(self, engine: AsyncEngine, message_mapper: OutboxMessageRowMapper) -> None:
        self._engine = engine
        self._message_mapper = message_mapper

    async def claim_epoch(self, session_id: UUID) -> int:
        with storage_errors():
            async with self._engine.begin() as connection:
                epoch = await connection.scalar(self.next_epoch(session_id))
        if epoch is None:
            raise SessionErasedError()
        return epoch

    async def require_epoch(self, session_id: UUID, epoch: int) -> None:
        with storage_errors():
            async with self._engine.connect() as connection:
                refusal = await self._refusal(connection, session_id, epoch)
        if refusal is not None:
            raise refusal

    async def append_many(
        self, session_id: UUID, epoch: int, events: Sequence[SessionEvent], messages: Sequence[OutboundEvent] = ()
    ) -> None:
        with storage_errors():
            try:
                async with self._engine.begin() as connection:
                    # Only a connection creates the row of a session, so a late write cannot bring an erased one back.
                    if await connection.scalar(self.touch_session(session_id, epoch, events)) is None:
                        raise await self._refusal(connection, session_id, epoch) or SessionReplacedError()
                    if events:
                        await connection.execute(self.insert_events(events))
                    if messages:
                        await connection.execute(insert_messages(self._message_mapper, messages))
            except IntegrityError as exc:
                if is_unique_violation(exc):
                    raise EventSeqConflictError() from exc
                raise

    async def list_events(self, session_id: UUID) -> list[SessionEvent]:
        with storage_errors():
            async with self._engine.connect() as connection:
                rows = (await connection.execute(self.select_events(session_id))).mappings().all()
        return [SessionEventRowMapper.to_domain(row) for row in rows]

    @staticmethod
    def next_epoch(session_id: UUID) -> Executable:
        return (
            insert(sessions)
            .values(session_id=session_id, connection_epoch=1)
            .on_conflict_do_update(
                index_elements=[sessions.c.session_id],
                set_={"connection_epoch": sessions.c.connection_epoch + 1, "updated_at": func.now()},
                where=sessions.c.erased_at.is_(None),
            )
            .returning(sessions.c.connection_epoch)
        )

    @staticmethod
    def touch_session(session_id: UUID, epoch: int, events: Sequence[SessionEvent]) -> Executable:
        statement = (
            update(sessions)
            .where(
                sessions.c.session_id == session_id,
                sessions.c.connection_epoch == epoch,
                sessions.c.erased_at.is_(None),
            )
            .values(updated_at=func.now())
            .returning(sessions.c.session_id)
        )
        for event in events:
            if isinstance(event, SessionStarted) and event.context is not None:
                statement = statement.values(workspace_id=event.context.workspace_id)
            elif isinstance(event, CandidateMessage):
                first_answer_at = func.coalesce(sessions.c.first_answer_at, event.occurred_at)
                statement = statement.values(first_answer_at=first_answer_at)
            elif isinstance(event, InterviewerMessage):
                statement = statement.values(reply_failures=0, failing_since=None)
            elif isinstance(event, SessionCompleted | SessionFailed | SessionAbandoned):
                statement = statement.values(finished_at=event.occurred_at)
        return statement

    @staticmethod
    def insert_events(events: Sequence[SessionEvent]) -> Insert:
        rows = [SessionEventRowMapper.to_row(event) for event in events]
        return insert(session_events).values([{**row, "payload": storable(row["payload"])} for row in rows])

    @staticmethod
    def select_events(session_id: UUID) -> Select:
        return select(session_events).where(session_events.c.session_id == session_id).order_by(session_events.c.seq)

    @staticmethod
    async def _refusal(connection: AsyncConnection, session_id: UUID, epoch: int) -> SessionError | None:
        query = select(sessions.c.connection_epoch, sessions.c.erased_at).where(sessions.c.session_id == session_id)
        row = (await connection.execute(query)).one_or_none()
        if row is not None and row.erased_at is not None:
            return SessionErasedError()
        if row is None or row.connection_epoch != epoch:
            return SessionReplacedError()
        return None
