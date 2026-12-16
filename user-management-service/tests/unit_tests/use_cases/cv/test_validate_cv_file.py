import pytest
from src.application.use_cases.cv.validate_cv_file import validate_cv_file
from src.config import settings
from src.domain.exceptions.cv_upload_errors import (
    CVUploadError,
    EmptyFileError,
    FileTooLargeError,
    InvalidPDFError,
    UnsupportedMediaTypeError,
)


def test_pdf_is_accepted() -> None:
    validate_cv_file(b"%PDF-1.4\nresume", "application/pdf")


@pytest.mark.parametrize(
    ("body", "content_type", "error"),
    [
        (b"not-a-pdf", "application/pdf", InvalidPDFError),
        (b"", "application/pdf", EmptyFileError),
        (b"%PDF-1.4", "text/plain", UnsupportedMediaTypeError),
        (b"%PDF-" + bytes(settings.s3_settings.cv_max_upload_bytes), "application/pdf", FileTooLargeError),
    ],
    ids=["not a pdf", "empty", "other type", "too large"],
)
def test_other_files_are_rejected(body: bytes, content_type: str, error: type[CVUploadError]) -> None:
    with pytest.raises(error):
        validate_cv_file(body, content_type)
