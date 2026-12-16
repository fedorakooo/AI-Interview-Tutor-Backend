from collections.abc import Callable
from uuid import UUID

from platform_core.identity.emails import AccountEmails
from platform_core.identity.errors import InvalidLinkError, UserNotFoundError
from platform_core.identity.interfaces import IIdentityUnitOfWork
from platform_core.identity.tokens import LinkType, TokenService


class RequestEmailVerification:
    def __init__(self, unit_of_work: Callable[[], IIdentityUnitOfWork], emails: AccountEmails) -> None:
        self._unit_of_work = unit_of_work
        self._emails = emails

    async def __call__(self, user_id: UUID) -> None:
        async with self._unit_of_work() as uow:
            user = await uow.users.get(user_id)
            if user is None:
                raise UserNotFoundError("User not found")
            if not user.is_email_verified and not user.is_blocked:
                await self._emails.send_verification(uow.outbox, user)


class VerifyEmail:
    def __init__(self, unit_of_work: Callable[[], IIdentityUnitOfWork], tokens: TokenService) -> None:
        self._unit_of_work = unit_of_work
        self._tokens = tokens

    async def __call__(self, token: str) -> None:
        error = InvalidLinkError("Invalid or expired verification token")
        claims = self._tokens.read_link(token, LinkType.EMAIL_VERIFY, error)
        async with self._unit_of_work() as uow:
            user = await uow.users.get(claims.user_id, for_update=True)
            if user is None or user.is_email_verified or not claims.is_current(user):
                raise error
            user.is_email_verified = True
            await uow.users.save(user)
