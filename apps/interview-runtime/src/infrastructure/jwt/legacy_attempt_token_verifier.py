from uuid import UUID

from jwt_handler.exceptions import TokenError
from jwt_handler.interfaces import ICandidateInterviewTokenVerifier

from src.domain.exceptions.session_token_error import InvalidSessionTokenError
from src.domain.interfaces.clients.session_token_verifier import ISessionTokenVerifier


class LegacyAttemptTokenVerifier(ISessionTokenVerifier):
    def __init__(self, verifier: ICandidateInterviewTokenVerifier) -> None:
        self._verifier = verifier

    def verify(self, token: str) -> UUID:
        try:
            return UUID(self._verifier.verify(token)["sub"])
        except (TokenError, ValueError) as exc:
            raise InvalidSessionTokenError() from exc
