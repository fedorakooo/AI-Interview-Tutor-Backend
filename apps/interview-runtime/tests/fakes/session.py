from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID

from src.domain.exceptions.session_errors import SessionBusyError
from src.domain.interfaces.session.session_lock import ISessionLock


class InMemoryLock(ISessionLock):
    def __init__(self) -> None:
        self.held: set[UUID] = set()

    @asynccontextmanager
    async def hold(self, session_id: UUID) -> AsyncIterator[None]:
        if session_id in self.held:
            raise SessionBusyError()
        self.held.add(session_id)
        try:
            yield
        finally:
            self.held.discard(session_id)
