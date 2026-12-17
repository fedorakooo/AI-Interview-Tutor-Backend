import asyncio
import logging
from uuid import uuid4

import pytest
from redis.exceptions import RedisError
from src.domain.exceptions.dependency_errors import DependencyUnavailableError
from src.domain.exceptions.session_errors import SessionBusyError
from src.infrastructure.redis.session_lock import RENEW_SCRIPT, SessionLock
from src.infrastructure.redis.session_presence import SessionPresence

SESSION_ID = uuid4()


class FakeRedis:
    """Keeps values and their time to live, which only a test can let pass."""

    def __init__(self) -> None:
        self.values: dict[str, str] = {}
        self.renewals = 0
        self.failures = 0

    async def set(self, key: str, value: str, nx: bool = False, px: int | None = None, ex: int | None = None) -> bool:
        if nx and key in self.values:
            return False
        self.values[key] = value
        return True

    async def eval(self, script: str, numkeys: int, key: str, token: str, *args: object) -> int:
        if self.failures:
            self.failures -= 1
            raise RedisError("down")
        if self.values.get(key) != token:
            return 0
        if script == RENEW_SCRIPT:
            self.renewals += 1
        else:
            del self.values[key]
        return 1


class BrokenRedis:
    async def set(self, *args, **kwargs) -> bool:
        raise RedisError("down")


async def test_lock_is_exclusive_and_released() -> None:
    redis = FakeRedis()
    lock = SessionLock(redis, wait_seconds=0.05)

    async with lock.hold(SESSION_ID):
        with pytest.raises(SessionBusyError):
            async with lock.hold(SESSION_ID):
                pass
        async with lock.hold(uuid4()):
            pass

    async with lock.hold(SESSION_ID):
        pass
    assert redis.values == {}


async def test_lock_is_released_when_the_body_fails() -> None:
    redis = FakeRedis()
    lock = SessionLock(redis, wait_seconds=0.05)

    with pytest.raises(RuntimeError):
        async with lock.hold(SESSION_ID):
            raise RuntimeError("boom")

    assert redis.values == {}


async def test_lock_is_renewed_until_the_holder_is_done() -> None:
    redis = FakeRedis()

    async with SessionLock(redis, ttl_seconds=0.03).hold(SESSION_ID):
        await asyncio.sleep(0.1)
        renewals = redis.renewals
    await asyncio.sleep(0.05)

    assert renewals >= 2
    assert redis.renewals == renewals
    assert redis.values == {}


async def test_renewal_goes_on_after_a_failure_of_redis() -> None:
    redis = FakeRedis()

    async with SessionLock(redis, ttl_seconds=0.03).hold(SESSION_ID):
        redis.failures = 1
        await asyncio.sleep(0.1)

    assert redis.renewals >= 1


async def test_lost_lock_is_neither_renewed_nor_released(caplog: pytest.LogCaptureFixture) -> None:
    redis = FakeRedis()
    key = f"interview:lock:{SESSION_ID}"

    with caplog.at_level(logging.WARNING):
        async with SessionLock(redis, ttl_seconds=0.03).hold(SESSION_ID):
            redis.values[key] = "another holder"
            await asyncio.sleep(0.05)

    assert redis.renewals == 0
    assert redis.values == {key: "another holder"}
    assert "expired before it was renewed" in caplog.text


async def test_holder_that_hangs_does_not_keep_the_lock_forever() -> None:
    redis = FakeRedis()

    async with SessionLock(redis, ttl_seconds=0.03, max_hold_seconds=0.03).hold(SESSION_ID):
        await asyncio.sleep(0.1)
        renewals = redis.renewals
        await asyncio.sleep(0.05)
        assert redis.renewals == renewals


async def test_failure_to_release_does_not_fail_the_finished_turn() -> None:
    redis = FakeRedis()

    async with SessionLock(redis).hold(SESSION_ID):
        redis.failures = 1


async def test_presence_keeps_only_the_latest_connection_releasable() -> None:
    presence = SessionPresence(FakeRedis())

    old = await presence.claim(SESSION_ID)
    new = await presence.claim(SESSION_ID)

    assert await presence.release(SESSION_ID, old) is False
    assert await presence.release(SESSION_ID, new) is True
    assert await presence.release(SESSION_ID, new) is False


async def test_redis_failure_becomes_a_dependency_error() -> None:
    with pytest.raises(DependencyUnavailableError):
        async with SessionLock(BrokenRedis()).hold(SESSION_ID):
            pass
