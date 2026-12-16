from collections.abc import Callable
from dataclasses import dataclass
from uuid import UUID

from platform_core.identity.entities import User
from platform_core.identity.errors import (
    InvalidCredentialsError,
    InvalidMfaCodeError,
    MfaAlreadyConfiguredError,
    MfaNotConfiguredError,
    UserNotFoundError,
)
from platform_core.identity.interfaces import IIdentityUnitOfWork
from platform_core.identity.mfa.totp import generate_secret, is_code_valid

ISSUER = "AI-Interview-Tutor"


def require_mfa_code(user: User, code: str | None) -> None:
    """An account with a second factor must prove it before it gets tokens."""
    if user.mfa_secret and (code is None or not is_code_valid(user.mfa_secret, code)):
        raise InvalidCredentialsError()


@dataclass(frozen=True)
class MfaSetup:
    secret: str
    otpauth_uri: str


class SetUpMfa:
    def __init__(self, unit_of_work: Callable[[], IIdentityUnitOfWork]) -> None:
        self._unit_of_work = unit_of_work

    async def __call__(self, user_id: UUID) -> MfaSetup:
        async with self._unit_of_work() as uow:
            user = await uow.users.get(user_id, for_update=True)
            if user is None:
                raise UserNotFoundError(f"User {user_id} not found")
            if user.mfa_secret:
                raise MfaAlreadyConfiguredError()
            secret = generate_secret()
            user.set_mfa_secret(secret)
            await uow.users.save(user)
            uow.audit.record("user.mfa_enabled", actor_user_id=user_id, target_type="user", target_id=user_id)
        uri = f"otpauth://totp/{ISSUER}:{user.email}?secret={secret}&issuer={ISSUER}&digits=6"
        return MfaSetup(secret, uri)


class VerifyMfa:
    def __init__(self, unit_of_work: Callable[[], IIdentityUnitOfWork]) -> None:
        self._unit_of_work = unit_of_work

    async def __call__(self, user_id: UUID, code: str) -> None:
        async with self._unit_of_work() as uow:
            user = await uow.users.get(user_id)
        if user is None:
            raise UserNotFoundError(f"User {user_id} not found")
        if not user.mfa_secret:
            raise MfaNotConfiguredError()
        if not is_code_valid(user.mfa_secret, code):
            raise InvalidMfaCodeError()
