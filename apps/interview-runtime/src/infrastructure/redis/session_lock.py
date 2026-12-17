import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID, uuid4

from redis.asyncio import Redis
from redis.exceptions import RedisError
from src.domain.exceptions.dependency_errors import DependencyUnavailableError
from src.domain.exceptions.session_errors import SessionBusyError
from src.domain.interfaces.session.session_lock import ISessionLock

logger = logging.getLogger(__name__)

RELEASE_SCRIPT = "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) else return 0 end"
RENEW_SCRIPT = (
    "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('pexpire', KEYS[1], ARGV[2]) else return 0 end"
)


# The lock only keeps two turns from calling the models at once. A lost lock cannot damage the journal: the connection
# epoch and the unique seq in the database refuse the write of the second holder.
class SessionLock(ISessionLock):
    def __init__(
        self,
        client: Redis,
        # After a crash of the holder the session stays busy for this time.
        ttl_seconds: float = 15.0,
        wait_seconds: float = 2.0,
        # A holder that hangs must not keep the session forever.
        max_hold_seconds: float = 900.0,
    ) -> None:
        self._client = client
        self._ttl_ms = int(ttl_seconds * 1000)
        self._wait_seconds = wait_seconds
        self._max_hold_seconds = max_hold_seconds

    @asynccontextmanager
    async def hold(self, session_id: UUID) -> AsyncIterator[None]:
        key = f"interview:lock:{session_id}"
        token = uuid4().hex
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self._wait_seconds
        while not await self._acquire(key, token):
            if loop.time() >= deadline:
                raise SessionBusyError()
            await asyncio.sleep(0.05)
        renewal = asyncio.create_task(self._renew(session_id, key, token))
        try:
            yield
        finally:
            renewal.cancel()
            await asyncio.gather(renewal, return_exceptions=True)
            await self._release(session_id, key, token)

    async def _acquire(self, key: str, token: str) -> bool:
        try:
            return bool(await self._client.set(key, token, nx=True, px=self._ttl_ms))
        except RedisError as exc:
            raise DependencyUnavailableError() from exc

    async def _renew(self, session_id: UUID, key: str, token: str) -> None:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self._max_hold_seconds
        while loop.time() < deadline:
            await asyncio.sleep(self._ttl_ms / 3000)
            try:
                if not await self._client.eval(RENEW_SCRIPT, 1, key, token, str(self._ttl_ms)):
                    logger.warning("The lock of session %s expired before it was renewed", session_id)
                    return
            except RedisError:
                # The next attempt can still be in time.
                logger.warning("Renewing the lock of session %s failed", session_id)
        logger.warning("The lock of session %s is held for too long and is no longer renewed", session_id)

    async def _release(self, session_id: UUID, key: str, token: str) -> None:
        try:
            await self._client.eval(RELEASE_SCRIPT, 1, key, token)
        except RedisError:
            # The turn is already stored, so it must not fail. The lock expires by itself.
            logger.warning("Releasing the lock of session %s failed", session_id)
