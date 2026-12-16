from uuid import UUID

import jwt
from jwt.exceptions import PyJWTError
from shared_models.interview import INTERVIEW_SESSION_AUDIENCE

from src.domain.exceptions.session_token_error import InvalidSessionTokenError
from src.domain.interfaces.clients.session_token_verifier import ISessionTokenVerifier


class CoreSessionTokenVerifier(ISessionTokenVerifier):
    # Core issues this token from step 5.3 of the migration plan. ADR-0004 fixes its content (session id, purpose and
    # expiry) but not the claim names. Here they are sub, aud and exp.
    def __init__(self, public_key: str) -> None:
        self._public_key = public_key

    def verify(self, token: str) -> UUID:
        try:
            payload = jwt.decode(
                token,
                self._public_key,
                algorithms=["RS256"],
                audience=INTERVIEW_SESSION_AUDIENCE,
                options={"require": ["sub", "aud", "exp"]},
            )
            # A token for several audiences would be valid for another source too.
            if payload["aud"] != INTERVIEW_SESSION_AUDIENCE:
                raise InvalidSessionTokenError()
            return UUID(payload["sub"])
        except (PyJWTError, ValueError) as exc:
            raise InvalidSessionTokenError() from exc
