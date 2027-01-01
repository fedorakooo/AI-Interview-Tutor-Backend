from hashlib import sha256
from uuid import UUID

from redis.asyncio import Redis

from platform_core.identity.interfaces import IOAuthStateStore, IPendingMfaStore, IRefreshTokenStore

OAUTH_STATE_TTL_SECONDS = 600
MFA_SETUP_TTL_SECONDS = 600


class RedisRefreshTokenStore(IRefreshTokenStore):
    def __init__(self, redis: Redis) -> None:
        self._redis = redis

    async def is_revoked(self, token: str) -> bool:
        # The first versions stored the token itself.
        return bool(await self._redis.exists(self._build_key(token), f"refresh-key:{token}"))

    async def revoke(self, token: str, ttl_seconds: int) -> bool:
        return bool(await self._redis.set(self._build_key(token), "1", ex=ttl_seconds, nx=True))

    @staticmethod
    def _build_key(token: str) -> str:
        return f"refresh-key:{sha256(token.encode()).hexdigest()}"


class RedisPendingMfaStore(IPendingMfaStore):
    def __init__(self, redis: Redis) -> None:
        self._redis = redis

    @staticmethod
    def _build_key(user_id: UUID, auth_version: int) -> str:
        return f"mfa-setup:{user_id}:{auth_version}"

    async def authorize_replacement(self, user_id: UUID, auth_version: int, token: str) -> None:
        await self.discard(user_id, auth_version)
        key = self._build_key(user_id, auth_version) + ":recovery"
        await self._redis.set(key, sha256(token.encode()).hexdigest(), ex=MFA_SETUP_TTL_SECONDS)

    async def permits_replacement(self, user_id: UUID, auth_version: int, token: str) -> bool:
        key = self._build_key(user_id, auth_version) + ":recovery"
        digest: str | None = await self._redis.get(key)
        return digest == sha256(token.encode()).hexdigest()

    async def save(self, user_id: UUID, auth_version: int, secret: str) -> None:
        await self._redis.set(self._build_key(user_id, auth_version), secret, ex=MFA_SETUP_TTL_SECONDS)

    async def get(self, user_id: UUID, auth_version: int) -> str | None:
        secret: str | None = await self._redis.get(self._build_key(user_id, auth_version))
        return secret

    async def discard(self, user_id: UUID, auth_version: int) -> None:
        key = self._build_key(user_id, auth_version)
        await self._redis.delete(key, key + ":recovery")


class RedisOAuthStateStore(IOAuthStateStore):
    def __init__(self, redis: Redis) -> None:
        self._redis = redis

    async def save(self, state: str, provider: str) -> None:
        await self._redis.set(f"oauth-state:{state}", provider, ex=OAUTH_STATE_TTL_SECONDS)

    async def take(self, state: str) -> str | None:
        provider: str | None = await self._redis.getdel(f"oauth-state:{state}")
        return provider
