from src.domain.exceptions.interview_service_error import InterviewServiceError


class SessionError(InterviewServiceError):
    """Base exception for interview session errors."""


class SessionCompletedError(SessionError):
    """Raised when a candidate answer arrives after the interview session is completed."""


class SessionFailedError(SessionError):
    """Raised when the interview session has ended because the service could not continue it."""


class SessionAbandonedError(SessionError):
    """Raised when the interview session has ended because the candidate did nothing for too long."""


class SessionExpiredError(SessionError):
    """Raised when the first answer arrives after the deadline for the start of the interview."""


class HintUnavailableError(SessionError):
    """Raised when the open question checks no topic of the rubric, so there is nothing to give a hint about."""


class SessionBusyError(SessionError):
    """Raised when the exclusive turn lock of the session cannot be acquired in time."""


class SessionReplacedError(SessionError):
    """Raised when a newer connection of the same session has taken over from this one."""


class SessionErasedError(SessionError):
    """Raised when the data of the session was erased, so the session cannot continue or start again."""


class TurnConflictError(SessionError):
    """Raised when a command repeats the id of a stored turn with different content."""


class NoPendingQuestionError(SessionError):
    """Raised when a candidate answer arrives while the interviewer has no open question."""


class EventSeqConflictError(SessionError):
    """Raised when an event with the same sequence number is already in the session journal."""


class InconsistentJournalError(SessionError):
    """Raised when the session journal violates an ordering, reference or quote rule."""


class EmptyInterviewerMessageError(SessionError):
    """Raised when the interviewer model returns no text and there is no fallback question."""
