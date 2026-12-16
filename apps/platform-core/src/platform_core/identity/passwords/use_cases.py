from collections.abc import Callable
from uuid import UUID

from jwt_handler.exceptions import InvalidTokenError

from platform_core.identity.emails import AccountEmails
from platform_core.identity.errors import InvalidCredentialsError, InvalidLinkError, UserBlockedError
from platform_core.identity.interfaces import IIdentityUnitOfWork
from platform_core.identity.password_hashing import hash_password, is_password_correct
from platform_core.identity.tokens import LinkType, TokenService


class RequestPasswordReset:
    """Does not tell whether the account exists."""

    def __init__(self, unit_of_work: Callable[[], IIdentityUnitOfWork], emails: AccountEmails) -> None:
        self._unit_of_work = unit_of_work
        self._emails = emails

    async def __call__(self, email: str) -> None:
        async with self._unit_of_work() as uow:
            user = await uow.users.get_by_email(email)
            if user is not None and not user.is_blocked:
                await self._emails.send_password_reset(uow.outbox, user)


class ResetPassword:
    def __init__(self, unit_of_work: Callable[[], IIdentityUnitOfWork], tokens: TokenService) -> None:
        self._unit_of_work = unit_of_work
        self._tokens = tokens

    async def __call__(self, token: str, new_password: str) -> None:
        error = InvalidLinkError("Invalid or expired reset token")
        claims = self._tokens.read_link(token, LinkType.PASSWORD_RESET, error)
        async with self._unit_of_work() as uow:
            user = await uow.users.get(claims.user_id, for_update=True)
            if user is None or not claims.is_current(user):
                raise error
            user.set_password(await hash_password(new_password))
            await uow.users.save(user)


class ChangePassword:
    def __init__(self, unit_of_work: Callable[[], IIdentityUnitOfWork]) -> None:
        self._unit_of_work = unit_of_work

    async def __call__(self, user_id: UUID, auth_version: int, current_password: str, new_password: str) -> None:
        async with self._unit_of_work() as uow:
            user = await uow.users.get(user_id, for_update=True)
            # The session can be revoked between the check of the request and the lock of the row.
            if user is None or user.auth_version != auth_version:
                raise InvalidTokenError()
            if user.is_blocked:
                raise UserBlockedError(user.username)
            if not await is_password_correct(current_password, user.hashed_password):
                raise InvalidCredentialsError()
            user.set_password(await hash_password(new_password))
            await uow.users.save(user)
