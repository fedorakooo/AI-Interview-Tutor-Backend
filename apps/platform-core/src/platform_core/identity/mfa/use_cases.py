from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256
from secrets import token_hex
from urllib.parse import quote
from uuid import UUID

from jwt_handler.exceptions import InvalidTokenError

from platform_core.identity.entities import User
from platform_core.identity.errors import (
    InvalidCredentialsError,
    InvalidMfaCodeError,
    MfaAlreadyConfiguredError,
    MfaNotConfiguredError,
    RecoveryLoginRequiredError,
    UserNotFoundError,
)
from platform_core.identity.interfaces import IIdentityUnitOfWork, IPendingMfaStore
from platform_core.identity.mfa.totp import generate_secret, is_code_valid

ISSUER = "AI-Interview-Tutor"
RECOVERY_CODES_PER_SET = 10


def hash_recovery_code(code: str) -> str:
    """Only store a digest. Each code has 128 independent random bits."""
    return sha256(code.strip().replace("-", "").lower().encode()).hexdigest()


async def _issue_codes(uow: IIdentityUnitOfWork, user_id: UUID) -> list[str]:
    codes = [token_hex(16) for _ in range(RECOVERY_CODES_PER_SET)]
    await uow.users.replace_recovery_codes(user_id, [hash_recovery_code(code) for code in codes])
    return ["-".join(code[i : i + 8] for i in range(0, len(code), 8)) for code in codes]


def require_mfa_code(user: User, code: str | None) -> None:
    """An account with a second factor must prove it before it gets tokens."""
    if user.mfa_secret and (code is None or not is_code_valid(user.mfa_secret, code)):
        raise InvalidCredentialsError()


@dataclass(frozen=True, repr=False)
class MfaSetup:
    secret: str
    otpauth_uri: str


async def _lock_account(uow: IIdentityUnitOfWork, user_id: UUID, auth_version: int) -> User:
    # Serialize replacement and confirmation, including requests authenticated before another one activated MFA.
    user = await uow.users.get(user_id, for_update=True)
    if user is None:
        raise UserNotFoundError(f"User {user_id} not found")
    if user.auth_version != auth_version:
        raise InvalidTokenError()
    return user


async def _require_recovery_login(pending: IPendingMfaStore, user: User, token: str) -> None:
    if not user.mfa_secret or not await pending.permits_replacement(user.id, user.auth_version, token):
        raise RecoveryLoginRequiredError()


class SetUpMfa:
    """Start or restart enrollment without changing how the admin signs in."""

    def __init__(self, unit_of_work: Callable[[], IIdentityUnitOfWork], pending: IPendingMfaStore) -> None:
        self._unit_of_work = unit_of_work
        self._pending = pending

    async def __call__(self, user_id: UUID, auth_version: int, *, replacement_token: str | None = None) -> MfaSetup:
        async with self._unit_of_work() as uow:
            user = await _lock_account(uow, user_id, auth_version)
            if replacement_token is not None:
                await _require_recovery_login(self._pending, user, replacement_token)
            elif user.mfa_secret:
                raise MfaAlreadyConfiguredError()
            secret = generate_secret()
            await self._pending.save(user_id, auth_version, secret)
        label = quote(user.email, safe="")
        uri = f"otpauth://totp/{ISSUER}:{label}?secret={secret}&issuer={ISSUER}&digits=6"
        return MfaSetup(secret, uri)


class VerifyMfa:
    """Commit first enrollment or replacement only after proof from the pending device."""

    def __init__(self, unit_of_work: Callable[[], IIdentityUnitOfWork], pending: IPendingMfaStore) -> None:
        self._unit_of_work = unit_of_work
        self._pending = pending

    async def __call__(
        self, user_id: UUID, auth_version: int, code: str, *, replacement_token: str | None = None
    ) -> list[str] | None:
        async with self._unit_of_work() as uow:
            user = await _lock_account(uow, user_id, auth_version)
            if replacement_token is not None:
                await _require_recovery_login(self._pending, user, replacement_token)
            elif user.mfa_secret:
                if not is_code_valid(user.mfa_secret, code):
                    raise InvalidMfaCodeError()
                return None
            secret = await self._pending.get(user_id, auth_version)
            if not secret:
                raise MfaNotConfiguredError()
            if not is_code_valid(secret, code):
                raise InvalidMfaCodeError()
            await self._pending.discard(user_id, auth_version)
            user.set_mfa_secret(secret)
            await uow.users.save(user)
            action = "user.mfa_replaced" if replacement_token is not None else "user.mfa_enabled"
            uow.audit.record(action, actor_user_id=user_id, target_type="user", target_id=user_id)
            return await _issue_codes(uow, user_id)


class RotateRecoveryCodes:
    """Require the active authenticator even when the current session used a recovery code."""

    def __init__(self, unit_of_work: Callable[[], IIdentityUnitOfWork], pending: IPendingMfaStore) -> None:
        self._pending = pending
        self._unit_of_work = unit_of_work

    async def __call__(self, user_id: UUID, auth_version: int, code: str) -> list[str]:
        async with self._unit_of_work() as uow:
            user = await _lock_account(uow, user_id, auth_version)
            if not user.mfa_secret:
                raise MfaNotConfiguredError()
            if not is_code_valid(user.mfa_secret, code):
                raise InvalidMfaCodeError()
            await self._pending.discard(user_id, auth_version)
            uow.audit.record(
                "user.mfa_recovery_codes_rotated", actor_user_id=user_id, target_type="user", target_id=user_id
            )
            return await _issue_codes(uow, user_id)
