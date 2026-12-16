class CVUploadError(Exception):
    """Base error for CV files that are not accepted."""

    def __init__(self, message: str, error_code: str, http_status: int) -> None:
        super().__init__(message)
        self.message = message
        self.error_code = error_code
        self.http_status = http_status


class EmptyFileError(CVUploadError):
    def __init__(self) -> None:
        super().__init__("Uploaded file is empty", "FILE_EMPTY", 400)


class FileTooLargeError(CVUploadError):
    def __init__(self, max_size: int) -> None:
        super().__init__(f"File exceeds maximum size of {max_size} bytes", "FILE_TOO_LARGE", 413)


class InvalidPDFError(CVUploadError):
    def __init__(self) -> None:
        super().__init__("File does not appear to be a valid PDF", "INVALID_PDF", 400)


class UnsupportedMediaTypeError(CVUploadError):
    def __init__(self) -> None:
        super().__init__("Only application/pdf uploads are supported", "UNSUPPORTED_MEDIA_TYPE", 415)
