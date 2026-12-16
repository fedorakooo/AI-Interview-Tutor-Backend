from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from math import ceil
from typing import Any, cast
from uuid import UUID

from jwt_handler.dtos import TokenInfoDTO
from jwt_handler.exceptions import InvalidTokenError, TokenError
from jwt_handler.generators import AccessTokenGenerator, RefreshTokenGenerator
from jwt_handler.interfaces import ITokenHandler
from jwt_handler.value_objects import AuthType, RefreshTokenPayload, TokenType

from platform_core.identity.entities import User
from platform_core.identity.errors import InvalidLinkError
from platform_core.identity.legacy_roles import to_legacy_role


class LinkType(StrEnum):
    """Purpose of a token that is sent in an email."""

    PASSWORD_RESET = "PASSWORD_RESET"
    EMAIL_VERIFY = "EMAIL_VERIFY"


LINK_LIFETIME_MINUTES = {LinkType.PASSWORD_RESET: 30, LinkType.EMAIL_VERIFY: 60 * 24}


@dataclass(frozen=True)
class TokenClaims:
    """Claims of an access or a refresh token with a valid signature."""

    user_id: UUID
    is_blocked: bool
    ttl_seconds: int
    auth_version: Any

    def is_current(self, user: User) -> bool:
        return type(self.auth_version) is int and self.auth_version == user.auth_version


@dataclass(frozen=True)
class LinkClaims:
    user_id: UUID
    email: Any
    auth_version: Any

    def is_current(self, user: User) -> bool:
        """A new email address or a revoked session makes every older link useless."""
        return not user.is_blocked and self.email == user.email and self.auth_version == user.auth_version


class TokenService:
    """Issues and reads tokens. The format is shared with user-management-service and the frontend."""

    def __init__(self, handler: ITokenHandler) -> None:
        self._handler = handler
        self._access_tokens = AccessTokenGenerator(handler)
        self._refresh_tokens = RefreshTokenGenerator(handler)

    def issue(self, user: User) -> TokenInfoDTO:
        return TokenInfoDTO(
            access_token=self._access_tokens.generate_access_token(
                user_id=str(user.id),
                username=user.username,
                user_role=to_legacy_role(user.role),
                is_blocked=user.is_blocked,
                auth_version=user.auth_version,
            ),
            refresh_token=self._refresh_tokens.generate_refresh_token(
                user_id=str(user.id), username=user.username, auth_version=user.auth_version
            ),
            auth_type=AuthType.BEARER,
        )

    def read_access(self, token: str) -> TokenClaims:
        return self._read(token, TokenType.ACCESS, InvalidTokenError("Invalid access token"))

    def read_refresh(self, token: str) -> TokenClaims:
        return self._read(token, TokenType.REFRESH, InvalidTokenError())

    def issue_link(self, user: User, link_type: LinkType) -> str:
        payload = {
            "id": str(user.id),
            "username": user.email,
            "type": link_type,
            "auth_version": user.auth_version,
        }
        return self._handler.encode_jwt(
            cast(RefreshTokenPayload, payload), expire_minutes=LINK_LIFETIME_MINUTES[link_type]
        )

    def read_link(self, token: str, link_type: LinkType, error: InvalidLinkError) -> LinkClaims:
        try:
            payload = self._decode(token)
        except TokenError:
            raise error from None
        user_id = _read_user_id(payload)
        if payload.get("type") != link_type or user_id is None:
            raise error
        return LinkClaims(user_id, payload.get("username"), payload.get("auth_version"))

    def _read(self, token: str, token_type: TokenType, error: InvalidTokenError) -> TokenClaims:
        payload = self._decode(token)
        user_id = _read_user_id(payload)
        expires_at = payload.get("exp")
        if payload.get("type") != token_type or user_id is None or not isinstance(expires_at, int | float):
            raise error
        return TokenClaims(
            user_id=user_id,
            is_blocked=bool(payload.get("is_blocked")),
            ttl_seconds=ceil(expires_at - datetime.now(UTC).timestamp()),
            # Tokens from before the versions have no claim.
            auth_version=payload.get("auth_version", 0),
        )

    def _decode(self, token: str) -> Mapping[str, Any]:
        return cast(Mapping[str, Any], self._handler.decode_jwt(token))


def _read_user_id(payload: Mapping[str, Any]) -> UUID | None:
    try:
        return UUID(payload["id"])
    except (KeyError, ValueError, TypeError, AttributeError):
        return None
