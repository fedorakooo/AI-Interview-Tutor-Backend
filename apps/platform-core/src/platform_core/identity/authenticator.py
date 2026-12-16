from collections.abc import Callable

from jwt_handler.exceptions import InvalidTokenError

from platform_core.identity.errors import UserBlockedError
from platform_core.identity.interfaces import IIdentityUnitOfWork
from platform_core.identity.tokens import TokenService
from platform_core.platform.http.auth import IAuthenticator, Principal


class Authenticator(IAuthenticator):
    """Reads the account from the database on every request, so a block or a new role acts at once."""

    def __init__(self, unit_of_work: Callable[[], IIdentityUnitOfWork], tokens: TokenService) -> None:
        self._unit_of_work = unit_of_work
        self._tokens = tokens

    async def authenticate(self, access_token: str) -> Principal:
        claims = self._tokens.read_access(access_token)
        async with self._unit_of_work() as uow:
            user = await uow.users.get(claims.user_id)
        if user is None:
            raise InvalidTokenError("Invalid access token")
        if user.is_blocked or claims.is_blocked:
            raise UserBlockedError(user.username)
        if not claims.is_current(user):
            raise InvalidTokenError("Invalid access token")
        return Principal(user.id, user.username, user.role, user.auth_version)
