from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from docling.datamodel.base_models import ConversionStatus
from src.adapters.pdf_reader import DoclingPdfReader
from src.domain.errors import ExtractionFailedError, InvalidPDFError

CV_PDF = Path(__file__).parents[1] / "fixtures/cv_samples/cv.pdf"


def converted(text: str = "", *, valid: bool = True, status: ConversionStatus = ConversionStatus.SUCCESS) -> MagicMock:
    document = SimpleNamespace(export_to_markdown=lambda: text, pages={1: None, 2: None})
    return MagicMock(
        convert=MagicMock(
            return_value=SimpleNamespace(input=SimpleNamespace(valid=valid), status=status, document=document)
        )
    )


def reader_of(converter: MagicMock) -> DoclingPdfReader:
    with patch("src.adapters.pdf_reader.DocumentConverter", return_value=converter):
        return DoclingPdfReader()


def test_returns_markdown_and_marks_a_short_text() -> None:
    assert reader_of(converted("# Jane Doe")).read(b"%PDF-").warnings == ("low_char_count",)

    pdf = reader_of(converted("x" * 250, status=ConversionStatus.PARTIAL_SUCCESS)).read(b"%PDF-")

    assert (pdf.text, pdf.page_count, pdf.warnings) == ("x" * 250, 2, ())


def test_a_failed_extraction_can_be_repeated() -> None:
    with pytest.raises(ExtractionFailedError):
        reader_of(converted(status=ConversionStatus.FAILURE)).read(b"%PDF-")


@pytest.mark.parametrize("data", [b"%PDF-1.4 minimal", CV_PDF.read_bytes()[:3000]], ids=["garbage", "truncated"])
def test_docling_reports_a_damaged_file_as_invalid(data: bytes) -> None:
    with pytest.raises(InvalidPDFError):
        DoclingPdfReader(do_ocr=False, do_table_structure=False).read(data)


def test_options_are_passed_to_docling() -> None:
    with patch("src.adapters.pdf_reader.DocumentConverter") as converter:
        DoclingPdfReader(do_ocr=True, do_table_structure=False)

    (option,) = converter.call_args.kwargs["format_options"].values()
    assert option.pipeline_options.do_ocr is True
    assert option.pipeline_options.do_table_structure is False
