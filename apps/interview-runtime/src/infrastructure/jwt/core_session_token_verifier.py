from uuid import UUID

from jwt_handler.exceptions import TokenError
from jwt_handler.handlers import InterviewSessionTokenVerifier
from shared_models.interview import INTERVIEW_SESSION_AUDIENCE

from src.domain.exceptions.session_token_error import InvalidSessionTokenError
from src.domain.interfaces.clients.session_token_verifier import ISessionTokenVerifier


class CoreSessionTokenVerifier(ISessionTokenVerifier):
    def __init__(self, public_key: str) -> None:
        self._verifier = InterviewSessionTokenVerifier(public_key, INTERVIEW_SESSION_AUDIENCE)

    def verify(self, token: str) -> UUID:
        try:
            return self._verifier.verify(token)
        except TokenError as exc:
            raise InvalidSessionTokenError() from exc
