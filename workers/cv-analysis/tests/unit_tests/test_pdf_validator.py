import pytest
from src.domain.errors.cv_analysis import EmptyPDFError, InvalidPDFError, PDFTooLargeError
from src.domain.services.pdf_validator import validate_pdf_bytes


class TestPDFValidator:
    def test_accepts_valid_pdf(self) -> None:
        validate_pdf_bytes(b"%PDF-1.4\n%test", max_size=1024)

    def test_rejects_empty_file(self) -> None:
        with pytest.raises(EmptyPDFError):
            validate_pdf_bytes(b"", max_size=1024)

    def test_rejects_invalid_magic_bytes(self) -> None:
        with pytest.raises(InvalidPDFError):
            validate_pdf_bytes(b"NOTPDF", max_size=1024)

    def test_rejects_oversized_file(self) -> None:
        with pytest.raises(PDFTooLargeError):
            validate_pdf_bytes(b"%PDF-" + b"x" * 20, max_size=10)
