from uuid import UUID


class AssessmentNotFoundError(Exception):
    """There is no such report, or the person may not see it. The answer never tells which."""


class ReportNotReadyError(Exception):
    pass


class FeedbackNotFoundError(Exception):
    pass


class TranscriptAccessDeniedError(Exception):
    """The author of the complaint has not opened the transcript."""


class TranscriptNotReadyError(Exception):
    """The interview goes on, or it ended without a result."""


class SessionResultNotFoundError(Exception):
    """Interview Runtime does not know the session, or its data is erased."""


class RuntimeUnavailableError(Exception):
    """Interview Runtime gives no usable answer now."""


class InconsistentResultError(Exception):
    """The evidence does not match the transcript. The message holds only numbers and ids."""

    def __init__(self, session_id: UUID, reason: str) -> None:
        super().__init__(f"{reason} session_id={session_id}")
