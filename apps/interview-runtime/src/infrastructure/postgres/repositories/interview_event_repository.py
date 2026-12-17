from uuid import UUID

from sqlalchemy import Select, func, select
from sqlalchemy.dialects.postgresql import Insert, insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from src.domain.events.session_event import SessionEvent
from src.domain.events.session_started import SessionStarted
from src.domain.exceptions.session_errors import EventSeqConflictError
from src.domain.interfaces.repositories.interview_event_repository import IInterviewEventRepository
from src.infrastructure.mappers.session_event_row_mapper import SessionEventRowMapper
from src.infrastructure.postgres.errors import is_unique_violation, storage_errors
from src.infrastructure.postgres.json_document import storable
from src.infrastructure.postgres.tables import session_events, sessions


class InterviewEventRepository(IInterviewEventRepository):
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def append(self, event: SessionEvent) -> None:
        with storage_errors():
            try:
                async with self._engine.begin() as connection:
                    await connection.execute(self.touch_session(event))
                    await connection.execute(self.insert_event(event))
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
    def touch_session(event: SessionEvent) -> Insert:
        context = event.context if isinstance(event, SessionStarted) else None
        statement = insert(sessions).values(
            session_id=event.session_id, workspace_id=context.workspace_id if context else None
        )
        return statement.on_conflict_do_update(
            index_elements=[sessions.c.session_id],
            set_={
                "workspace_id": func.coalesce(sessions.c.workspace_id, statement.excluded.workspace_id),
                "updated_at": func.now(),
            },
        )

    @staticmethod
    def insert_event(event: SessionEvent) -> Insert:
        row = SessionEventRowMapper.to_row(event)
        return insert(session_events).values({**row, "payload": storable(row["payload"])})

    @staticmethod
    def select_events(session_id: UUID) -> Select:
        return select(session_events).where(session_events.c.session_id == session_id).order_by(session_events.c.seq)
