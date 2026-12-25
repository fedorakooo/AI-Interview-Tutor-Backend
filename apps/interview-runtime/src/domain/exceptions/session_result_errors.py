from src.domain.exceptions.interview_service_error import InterviewServiceError


class SessionResultError(InterviewServiceError):
    """Base exception for errors of a session result."""


class SessionNotCompletedError(SessionResultError):
    """Raised when the result is requested before the interview session is completed."""


class SessionResultNotFoundError(SessionResultError):
    """Raised when Platform Core asks about a session that is unknown or erased."""
