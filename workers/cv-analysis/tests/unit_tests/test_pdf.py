import pytest
from src.domain.errors import EmptyPDFError, InvalidPDFError, PDFTooLargeError
from src.domain.pdf import validate_pdf


def test_accepts_a_pdf() -> None:
    validate_pdf(b"%PDF-1.4\n%test", max_size=1024)


@pytest.mark.parametrize(
    ("data", "error"),
    [(b"", EmptyPDFError), (b"NOTPDF", InvalidPDFError), (b"%PDF-" + b"x" * 1024, PDFTooLargeError)],
)
def test_rejects_other_files(data: bytes, error: type[Exception]) -> None:
    with pytest.raises(error):
        validate_pdf(data, max_size=1024)
