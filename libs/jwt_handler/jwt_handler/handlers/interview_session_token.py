from datetime import datetime
from uuid import UUID

import jwt
from jwt.exceptions import ExpiredSignatureError, InvalidTokenError

from jwt_handler.config import settings
from jwt_handler.exceptions import ExpiredSignatureError as CustomExpiredSignatureError
from jwt_handler.exceptions import InvalidTokenError as CustomInvalidTokenError


class InterviewSessionTokenIssuer:
    """Signs the connection token of an interview session. It holds only the session id, the purpose and the expiry."""

    def __init__(self, private_key: str, audience: str) -> None:
        self._private_key = private_key
        self._audience = audience

    def issue(self, session_id: UUID, expires_at: datetime) -> str:
        claims = {"sub": str(session_id), "aud": self._audience, "exp": expires_at}
        return jwt.encode(claims, self._private_key, algorithm=settings.algorithm)


class InterviewSessionTokenVerifier:
    def __init__(self, public_key: str, audience: str) -> None:
        self._public_key = public_key
        self._audience = audience

    def verify(self, token: str) -> UUID:
        """Return the session id."""
        try:
            payload = jwt.decode(
                token,
                self._public_key,
                algorithms=[settings.algorithm],
                audience=self._audience,
                options={"require": ["sub", "aud", "exp"]},
            )
        except ExpiredSignatureError as exc:
            raise CustomExpiredSignatureError from exc
        except InvalidTokenError as exc:
            raise CustomInvalidTokenError from exc
        # A token for several audiences would be valid for another purpose too.
        if payload["aud"] != self._audience:
            raise CustomInvalidTokenError("Token has another purpose")
        try:
            return UUID(payload["sub"])
        except ValueError as exc:
            raise CustomInvalidTokenError("Token has no session id") from exc
