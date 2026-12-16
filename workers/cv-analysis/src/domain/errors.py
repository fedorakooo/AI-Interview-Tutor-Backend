class CVAnalysisError(Exception):
    """A failure with a code that the user interface can explain. The text has no CV content."""

    code = "CV_ANALYSIS_ERROR"
    retryable = False


class EmptyPDFError(CVAnalysisError):
    code = "FILE_EMPTY"


class PDFTooLargeError(CVAnalysisError):
    code = "FILE_TOO_LARGE"


class InvalidPDFError(CVAnalysisError):
    code = "INVALID_PDF"


class EmptyExtractionError(CVAnalysisError):
    code = "EXTRACTION_EMPTY"


class ExtractionFailedError(CVAnalysisError):
    code = "EXTRACTION_FAILED"
    retryable = True


class FileMissingError(CVAnalysisError):
    """The file is deleted, so the CV is deleted too."""

    code = "FILE_NOT_FOUND"


class S3DownloadError(CVAnalysisError):
    code = "S3_DOWNLOAD_FAILED"
    retryable = True


class LLMParseError(CVAnalysisError):
    code = "LLM_PARSE_ERROR"
    retryable = True


class LLMRateLimitError(CVAnalysisError):
    code = "LLM_RATE_LIMIT"
    retryable = True


class TransientAnalysisError(CVAnalysisError):
    code = "TRANSIENT_ERROR"
    retryable = True
