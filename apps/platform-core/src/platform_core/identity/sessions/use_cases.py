import logging
from collections.abc import Callable

from jwt_handler.dtos import TokenInfoDTO
from jwt_handler.exceptions import InvalidTokenError

from platform_core.identity.errors import InvalidCredentialsError, UserBlockedError
from platform_core.identity.interfaces import IIdentityUnitOfWork, IPendingMfaStore, IRefreshTokenStore
from platform_core.identity.mfa.use_cases import hash_recovery_code, require_mfa_code
from platform_core.identity.password_hashing import is_password_correct
from platform_core.identity.profile.inactivity import RecordActivity
from platform_core.identity.tokens import TokenService

logger = logging.getLogger(__name__)


class LogIn:
    def __init__(
        self,
        unit_of_work: Callable[[], IIdentityUnitOfWork],
        tokens: TokenService,
        record_activity: RecordActivity,
        pending: IPendingMfaStore,
    ) -> None:
        self._pending = pending
        self._unit_of_work = unit_of_work
        self._tokens = tokens
        self._record_activity = record_activity

    async def __call__(
        self, username: str, password: str, totp_code: str | None = None, recovery_code: str | None = None
    ) -> TokenInfoDTO:
        async with self._unit_of_work() as uow:
            user = await uow.users.get_by_username(username)
        if user is None:
            raise InvalidCredentialsError()
        if not await is_password_correct(password, user.hashed_password):
            logger.warning("Login rejected: invalid password for user_id=%s", user.id)
            raise InvalidCredentialsError()
        if user.is_blocked:
            raise UserBlockedError(user.username)
        if recovery_code is None:
            require_mfa_code(user, totp_code)
            tokens = self._tokens.issue(user)
        else:
            if totp_code is not None or not user.mfa_secret:
                raise InvalidCredentialsError()
            # Do not keep a database lock during password hashing. Recheck the version before consuming the code.
            async with self._unit_of_work() as uow:
                current = await uow.users.get(user.id, for_update=True)
                if current is None or current.auth_version != user.auth_version or not current.mfa_secret:
                    raise InvalidCredentialsError()
                if not await uow.users.consume_recovery_code(user.id, hash_recovery_code(recovery_code)):
                    raise InvalidCredentialsError()
                uow.audit.record(
                    "user.mfa_recovery_code_used", actor_user_id=user.id, target_type="user", target_id=user.id
                )
                user = current
                tokens = self._tokens.issue(user)
                await self._pending.authorize_replacement(user.id, user.auth_version, tokens.access_token)
        await self._record_activity(user)
        return tokens


class RefreshSession:
    """Exchanges a refresh token for a new pair. Every refresh token works once."""

    def __init__(
        self,
        unit_of_work: Callable[[], IIdentityUnitOfWork],
        tokens: TokenService,
        used_tokens: IRefreshTokenStore,
        record_activity: RecordActivity,
    ) -> None:
        self._unit_of_work = unit_of_work
        self._tokens = tokens
        self._used_tokens = used_tokens
        self._record_activity = record_activity

    async def __call__(self, refresh_token: str) -> TokenInfoDTO:
        claims = self._tokens.read_refresh(refresh_token)
        async with self._unit_of_work() as uow:
            user = await uow.users.get(claims.user_id)
        if user is None:
            raise InvalidTokenError()
        if user.is_blocked:
            raise UserBlockedError(user.username)
        if not claims.is_current(user) or claims.ttl_seconds <= 0:
            raise InvalidTokenError()
        if await self._used_tokens.is_revoked(refresh_token):
            raise InvalidTokenError()
        # Only one of two simultaneous requests wins here.
        if not await self._used_tokens.revoke(refresh_token, claims.ttl_seconds):
            raise InvalidTokenError()
        await self._record_activity(user)
        return self._tokens.issue(user)


class LogOut:
    def __init__(self, tokens: TokenService, used_tokens: IRefreshTokenStore) -> None:
        self._tokens = tokens
        self._used_tokens = used_tokens

    async def __call__(self, refresh_token: str) -> None:
        claims = self._tokens.read_refresh(refresh_token)
        if claims.ttl_seconds > 0:
            await self._used_tokens.revoke(refresh_token, claims.ttl_seconds)
