import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from functools import partial
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession, async_sessionmaker

from platform_core.billing.adapters.unit_of_work import BillingUnitOfWork
from platform_core.billing.application.interfaces import IBillingUnitOfWork, IPaymentLock
from platform_core.billing.domain.errors import PaymentBusyError

# An operation keeps its connection during the calls to the provider, so a slow provider must not take them all.
PARALLEL_OPERATIONS = 4
RETRY_SECONDS = 0.05


class PaymentLock(IPaymentLock):
    """An advisory lock of PostgreSQL that belongs to a connection and not to a transaction.

    The transactions of the operation run on the same connection, one after another. An operation that has to wait
    returns its connection between the attempts.
    """

    def __init__(self, session_factory: async_sessionmaker[AsyncSession], wait_seconds: float = 25) -> None:
        self._engine: AsyncEngine = session_factory.kw["bind"]
        self._wait_seconds = wait_seconds
        self._slots = asyncio.Semaphore(PARALLEL_OPERATIONS)

    @asynccontextmanager
    async def hold(self, workspace_id: UUID) -> AsyncIterator[Callable[[], IBillingUnitOfWork]]:
        key = int.from_bytes(workspace_id.bytes[:8], signed=True)
        deadline = asyncio.get_running_loop().time() + self._wait_seconds
        while True:
            async with self._slots, self._engine.connect() as connection:
                is_locked = await connection.scalar(select(func.pg_try_advisory_lock(key)))
                await connection.commit()
                if is_locked:
                    session_factory = async_sessionmaker(connection, expire_on_commit=False)
                    try:
                        yield partial(BillingUnitOfWork, session_factory)
                    finally:
                        await asyncio.shield(_unlock(connection, key))
                    return
            if asyncio.get_running_loop().time() > deadline:
                raise PaymentBusyError()
            await asyncio.sleep(RETRY_SECONDS)


async def _unlock(connection: AsyncConnection, key: int) -> None:
    """The pool would give a connection that still holds the lock to another operation, so a doubtful one is closed."""
    try:
        await connection.scalar(select(func.pg_advisory_unlock(key)))
        await connection.commit()
    except Exception:
        await connection.invalidate()
