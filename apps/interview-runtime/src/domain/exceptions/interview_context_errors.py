from src.domain.exceptions.interview_service_error import InterviewServiceError


class InterviewContextError(InterviewServiceError):
    """Base exception for errors while loading the context of an interview session."""


class InterviewContextNotFoundError(InterviewContextError):
    """Raised when the interview session does not exist."""


class InterviewNotReadyError(InterviewContextError):
    """Raised when the interview session cannot run now: a required CV is still analyzed, or the session is over."""


class InterviewContextUnavailableError(InterviewContextError):
    """Raised when the session context cannot be loaded from its source or is malformed."""
