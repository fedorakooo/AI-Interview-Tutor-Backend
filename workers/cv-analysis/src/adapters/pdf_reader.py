from io import BytesIO

from docling.datamodel.base_models import ConversionStatus, DocumentStream, InputFormat
from docling.datamodel.pipeline_options import PdfPipelineOptions, TableFormerMode
from docling.document_converter import DocumentConverter, PdfFormatOption

from src.application.interfaces import IPdfReader
from src.domain.errors import ExtractionFailedError, InvalidPDFError
from src.domain.pdf import PdfText

# A resume with less text is probably a scan that OCR could not read.
LOW_CHARACTER_COUNT = 200


class DoclingPdfReader(IPdfReader):
    """Extracts a PDF as Markdown with the layout analysis of Docling and optional OCR."""

    def __init__(self, do_ocr: bool = True, do_table_structure: bool = True) -> None:
        options = PdfPipelineOptions(do_ocr=do_ocr, do_table_structure=do_table_structure)
        options.table_structure_options.mode = TableFormerMode.ACCURATE
        self._converter = DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)})

    def read(self, data: bytes) -> PdfText:
        result = self._converter.convert(DocumentStream(name="cv.pdf", stream=BytesIO(data)), raises_on_error=False)
        if not result.input.valid:
            raise InvalidPDFError("The PDF is damaged or protected")
        if result.status not in {ConversionStatus.SUCCESS, ConversionStatus.PARTIAL_SUCCESS}:
            raise ExtractionFailedError("The text of the PDF was not extracted")
        text = result.document.export_to_markdown()
        is_short = len("".join(text.split())) < LOW_CHARACTER_COUNT
        return PdfText(
            text=text,
            page_count=max(len(result.document.pages), 1),
            warnings=("low_char_count",) if is_short else (),
        )
