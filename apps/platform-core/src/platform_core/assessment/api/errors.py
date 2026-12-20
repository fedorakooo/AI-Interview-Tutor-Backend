from platform_core.assessment.domain.errors import (
    AssessmentNotFoundError,
    FeedbackNotFoundError,
    ReportNotReadyError,
    RuntimeUnavailableError,
    SessionResultNotFoundError,
    TranscriptAccessDeniedError,
)
from platform_core.platform.http.errors import ErrorResponse, ErrorTable

ASSESSMENT_ERRORS: ErrorTable = {
    AssessmentNotFoundError: ErrorResponse(404, "REPORT_NOT_FOUND", "Report not found"),
    ReportNotReadyError: ErrorResponse(409, "REPORT_NOT_READY", "The report is not ready"),
    FeedbackNotFoundError: ErrorResponse(404, "REPORT_FEEDBACK_NOT_FOUND", "Report feedback not found"),
    TranscriptAccessDeniedError: ErrorResponse(
        403, "TRANSCRIPT_ACCESS_DENIED", "The author of the feedback has not opened the transcript"
    ),
    SessionResultNotFoundError: ErrorResponse(404, "TRANSCRIPT_NOT_FOUND", "The transcript does not exist any more"),
    RuntimeUnavailableError: ErrorResponse(503, "TRANSCRIPT_UNAVAILABLE", "The transcript is not available now"),
}
