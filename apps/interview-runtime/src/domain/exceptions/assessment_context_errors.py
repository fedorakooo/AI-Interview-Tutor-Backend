from src.domain.exceptions.interview_service_error import InterviewServiceError


class AssessmentContextError(InterviewServiceError):
    """Base exception for errors while loading the context of an interview session."""


class AssessmentContextNotFoundError(AssessmentContextError):
    """Raised when the interview session does not exist."""


class AssessmentNotReadyError(AssessmentContextError):
    """Raised when the interview session cannot start yet, for example while a required CV is still analyzed."""


class AssessmentContextUnavailableError(AssessmentContextError):
    """Raised when the session context cannot be loaded from its source or is malformed."""
