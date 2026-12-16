from dataclasses import dataclass

from src.domain.errors import EmptyPDFError, InvalidPDFError, PDFTooLargeError

PDF_MAGIC = b"%PDF-"


@dataclass(frozen=True)
class PdfText:
    text: str
    page_count: int
    method: str = "docling"
    warnings: tuple[str, ...] = ()


def validate_pdf(data: bytes, max_size: int) -> None:
    if not data:
        raise EmptyPDFError("The PDF is empty")
    if len(data) > max_size:
        raise PDFTooLargeError(f"The PDF is larger than {max_size} bytes")
    if not data.startswith(PDF_MAGIC):
        raise InvalidPDFError("The file is not a PDF")
