from datetime import datetime
from uuid import UUID

from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.training.adapters.runtime_erasure import RuntimeErasureRepository
from platform_core.training.adapters.session_repository import SessionRepository


async def take_expired_texts(now: datetime, uow: SqlAlchemyUnitOfWork, *, limit: int) -> list[UUID]:
    """Return the sessions whose texts have to be erased now, because the person left the organization 30 days ago.

    The transcripts in Interview Runtime are noted for the erasure here. The caller deletes its own texts about these
    sessions in the same transaction, which must see the rows of all workspaces.
    """
    session_ids = await SessionRepository(uow.session).take_expired_texts(now, limit)
    await RuntimeErasureRepository(uow.session).add(session_ids, now)
    return session_ids
