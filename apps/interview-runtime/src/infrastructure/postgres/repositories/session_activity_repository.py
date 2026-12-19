from datetime import datetime
from uuid import UUID

from sqlalchemy import Executable, Select, func, select, update
from sqlalchemy.ext.asyncio import AsyncEngine

from src.domain.exceptions.session_errors import SessionReplacedError
from src.domain.interfaces.repositories.session_activity_repository import ISessionActivityRepository
from src.domain.value_objects.inactive_session import InactiveSession
from src.domain.value_objects.reply_failures import ReplyFailures
from src.infrastructure.postgres.errors import storage_errors
from src.infrastructure.postgres.tables import sessions

# The same conditions as in the index ix_sessions_open_updated_at.
IS_OPEN = (
    sessions.c.first_answer_at.is_not(None),
    sessions.c.finished_at.is_(None),
    sessions.c.workspace_id.is_not(None),
)


class SessionActivityRepository(ISessionActivityRepository):
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def record_reply_failure(self, session_id: UUID, epoch: int, at: datetime) -> ReplyFailures:
        with storage_errors():
            async with self._engine.begin() as connection:
                row = (await connection.execute(self.count_failure(session_id, epoch, at))).one_or_none()
        if row is None:
            raise SessionReplacedError()
        return ReplyFailures(count=row.reply_failures, since=row.failing_since)

    async def list_inactive(self, before: datetime, limit: int) -> list[UUID]:
        with storage_errors():
            async with self._engine.connect() as connection:
                return list((await connection.scalars(self.select_inactive(before, limit))).all())

    async def claim_inactive(self, session_id: UUID, before: datetime) -> InactiveSession | None:
        with storage_errors():
            async with self._engine.begin() as connection:
                row = (await connection.execute(self.take_inactive(session_id, before))).one_or_none()
        if row is None:
            return None
        return InactiveSession(
            session_id=session_id, epoch=row.connection_epoch, is_waiting_for_reply=row.failing_since is not None
        )

    @staticmethod
    def count_failure(session_id: UUID, epoch: int, at: datetime) -> Executable:
        return (
            update(sessions)
            .where(sessions.c.session_id == session_id, sessions.c.connection_epoch == epoch)
            .values(
                reply_failures=sessions.c.reply_failures + 1,
                failing_since=func.coalesce(sessions.c.failing_since, at),
                updated_at=func.now(),
            )
            .returning(sessions.c.reply_failures, sessions.c.failing_since)
        )

    @staticmethod
    def select_inactive(before: datetime, limit: int) -> Select:
        return (
            select(sessions.c.session_id)
            .where(*IS_OPEN, sessions.c.updated_at < before)
            .order_by(sessions.c.updated_at)
            .limit(limit)
        )

    # The time of the activity stays, so a session is found again when its closing is interrupted.
    @staticmethod
    def take_inactive(session_id: UUID, before: datetime) -> Executable:
        return (
            update(sessions)
            .where(sessions.c.session_id == session_id, *IS_OPEN, sessions.c.updated_at < before)
            .values(connection_epoch=sessions.c.connection_epoch + 1)
            .returning(sessions.c.connection_epoch, sessions.c.failing_since)
        )
