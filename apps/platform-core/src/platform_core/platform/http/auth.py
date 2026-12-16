"""Finds out who sends a request. The rules for accounts live in the Identity module, which gives the authenticator.

Business modules take the ready dependencies from ``identity.public``.
"""

from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.security import OAuth2PasswordBearer

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/token")


@dataclass(frozen=True)
class Principal:
    """The account behind a request, as it is stored now and not as it was when the token was issued."""

    user_id: UUID
    username: str
    role: str
    auth_version: int


class IAuthenticator(ABC):
    @abstractmethod
    async def authenticate(self, access_token: str) -> Principal:
        """Return the account, or raise when the token or the account is not accepted."""


def install_authenticator(app: FastAPI, authenticator: IAuthenticator) -> None:
    app.state.authenticator = authenticator


async def authenticate_request(request: Request, token: Annotated[str, Depends(oauth2_scheme)]) -> Principal:
    authenticator: IAuthenticator = request.app.state.authenticator
    return await authenticator.authenticate(token)


def require_role(role: str) -> Callable[[Principal], Awaitable[Principal]]:
    async def check(principal: Annotated[Principal, Depends(authenticate_request)]) -> Principal:
        if principal.role != role:
            raise HTTPException(403, "Insufficient permissions")
        return principal

    return check
