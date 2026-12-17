from src.domain.exceptions.interview_service_error import InterviewServiceError


class InvalidSessionTokenError(InterviewServiceError):
    """Raised when the connection token is invalid, expired or has no valid session id."""

    def __init__(self, message: str = "Invalid interview token") -> None:
        super().__init__(message)
