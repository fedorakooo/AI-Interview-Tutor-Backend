from uuid import UUID

from jwt_handler.exceptions import TokenError
from jwt_handler.interfaces import ICandidateInterviewTokenVerifier
from shared_models.feature_flags.flags import feature_enabled

from src.domain.exceptions.session_token_error import InvalidSessionTokenError
from src.domain.interfaces.clients.session_token_verifier import ISessionTokenVerifier


# TEMP(step-5.12): accepts the candidate token of the old path while its feature flag is on.
class LegacyAttemptTokenVerifier(ISessionTokenVerifier):
    def __init__(self, verifier: ICandidateInterviewTokenVerifier) -> None:
        self._verifier = verifier

    def verify(self, token: str) -> UUID:
        if not feature_enabled("EMPLOYER_ASSESSMENT_DEMO", False):
            raise InvalidSessionTokenError()
        try:
            return UUID(self._verifier.verify(token)["sub"])
        except (TokenError, ValueError) as exc:
            raise InvalidSessionTokenError() from exc
