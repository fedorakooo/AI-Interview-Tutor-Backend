from platform_core.platform.http.errors import ErrorResponse, ErrorTable


class CvNotFoundError(Exception):
    """There is no such CV, or it belongs to another user or workspace. The answer never tells which."""


class CvConsentRequiredError(Exception):
    """The user has not accepted the current version of the consent to the external AI provider."""


class CvNotReadyError(Exception):
    """The analysis is still running or has failed, so there is nothing to use."""


class CvLimitReachedError(Exception):
    pass


class CvUnsupportedTypeError(Exception):
    pass


class CvFileEmptyError(Exception):
    pass


class CvFileTooLargeError(Exception):
    pass


class CvInvalidPdfError(Exception):
    pass


class CvStorageError(Exception):
    """The file storage did not answer."""


CV_ERRORS: ErrorTable = {
    CvNotFoundError: ErrorResponse(404, "CV_NOT_FOUND", "CV not found"),
    CvConsentRequiredError: ErrorResponse(
        409, "CV_CONSENT_REQUIRED", "Accept the transfer of the CV to the external AI provider first"
    ),
    CvNotReadyError: ErrorResponse(409, "CV_NOT_READY", "The analysis of the CV is not completed"),
    CvLimitReachedError: ErrorResponse(
        409, "CV_LIMIT_REACHED", "You already have 5 CVs here. Delete one of them first"
    ),
    CvUnsupportedTypeError: ErrorResponse(415, "UNSUPPORTED_MEDIA_TYPE", "Only PDF files are supported"),
    CvFileEmptyError: ErrorResponse(400, "FILE_EMPTY", "The file is empty"),
    CvFileTooLargeError: ErrorResponse(413, "FILE_TOO_LARGE", "The file is larger than 10 MB"),
    CvInvalidPdfError: ErrorResponse(400, "INVALID_PDF", "The file is not a valid PDF"),
    CvStorageError: ErrorResponse(503, "S3_UPLOAD_FAILED", "The file was not stored. Try again later"),
}
