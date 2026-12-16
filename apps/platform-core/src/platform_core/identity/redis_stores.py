from hashlib import sha256

from redis.asyncio import Redis

from platform_core.identity.interfaces import IOAuthStateStore, IRefreshTokenStore

OAUTH_STATE_TTL_SECONDS = 600


class RedisRefreshTokenStore(IRefreshTokenStore):
    """The keys are the same as in user-management-service, so a token that it revoked stays revoked."""

    def __init__(self, redis: Redis) -> None:
        self._redis = redis

    async def is_revoked(self, token: str) -> bool:
        # The first versions stored the token itself.
        return bool(await self._redis.exists(self.key(token), f"refresh-key:{token}"))

    async def revoke(self, token: str, ttl_seconds: int) -> bool:
        return bool(await self._redis.set(self.key(token), "1", ex=ttl_seconds, nx=True))

    @staticmethod
    def key(token: str) -> str:
        return f"refresh-key:{sha256(token.encode()).hexdigest()}"


class RedisOAuthStateStore(IOAuthStateStore):
    def __init__(self, redis: Redis) -> None:
        self._redis = redis

    async def save(self, state: str, provider: str) -> None:
        await self._redis.set(f"oauth-state:{state}", provider, ex=OAUTH_STATE_TTL_SECONDS)

    async def take(self, state: str) -> str | None:
        provider: str | None = await self._redis.getdel(f"oauth-state:{state}")
        return provider
