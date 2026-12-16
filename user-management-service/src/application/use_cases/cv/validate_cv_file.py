from src.config import settings
from src.domain.exceptions.cv_upload_errors import (
    EmptyFileError,
    FileTooLargeError,
    InvalidPDFError,
    UnsupportedMediaTypeError,
)

PDF_MAGIC = b"%PDF-"


def validate_cv_file(file_bytes: bytes, content_type: str) -> None:
    if content_type != "application/pdf":
        raise UnsupportedMediaTypeError()
    if len(file_bytes) == 0:
        raise EmptyFileError()
    if len(file_bytes) > settings.s3_settings.cv_max_upload_bytes:
        raise FileTooLargeError(settings.s3_settings.cv_max_upload_bytes)
    if not file_bytes.startswith(PDF_MAGIC):
        raise InvalidPDFError()
