from types import TracebackType
from typing import Self

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from platform_core.platform.db.interfaces import IUnitOfWork


class SqlAlchemyUnitOfWork(IUnitOfWork):
    """Owns the session. Modules build their repositories from ``session``, so it knows none of them."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory
        self._session: AsyncSession | None = None

    @classmethod
    def sharing(cls, other: "SqlAlchemyUnitOfWork") -> Self:
        """Open the transaction of another module with the repositories of this class. Only ``other`` ends it."""
        unit_of_work = cls(other._session_factory)
        unit_of_work._session = other.session
        return unit_of_work

    @property
    def session(self) -> AsyncSession:
        if self._session is None:
            raise RuntimeError("The unit of work has not been entered")
        return self._session

    async def __aenter__(self) -> Self:
        if self._session is not None:
            raise RuntimeError("The unit of work is already entered")
        self._session = self._session_factory()
        return self

    async def __aexit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, traceback: TracebackType | None
    ) -> None:
        session = self.session
        try:
            if exc_type is None:
                await session.commit()
            else:
                await session.rollback()
        finally:
            self._session = None
            await session.close()
