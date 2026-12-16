from pydantic import BaseModel
from shared_models.cv import CVData
from shared_models.messaging import EventEnvelope
from src.application.interfaces import ICVAnalyzer, IFileStorage, IPdfReader, IResultPublisher
from src.domain.pdf import PdfText

PDF = b"%PDF-1.4\ncontent"
CV = CVData(user_name="Jane Secret", specialization="Backend Developer")


class FakeStorage(IFileStorage):
    def __init__(self, data: bytes | Exception = PDF) -> None:
        self.data = data

    async def read(self, key: str) -> bytes:
        if isinstance(self.data, Exception):
            raise self.data
        return self.data


class FakeReader(IPdfReader):
    def __init__(self, result: str | Exception = "Jane Secret, backend developer") -> None:
        self.result = result

    def read(self, data: bytes) -> PdfText:
        if isinstance(self.result, Exception):
            raise self.result
        return PdfText(text=self.result, page_count=2)


class FakeAnalyzer(ICVAnalyzer):
    """Fails with each of the errors once, then returns the CV."""

    def __init__(self, *errors: Exception) -> None:
        self.errors = list(errors)
        self.calls: list[tuple[str, str]] = []

    async def analyze(self, content: str, operation_id: str) -> CVData:
        self.calls.append((content, operation_id))
        if self.errors:
            raise self.errors.pop(0)
        return CV


class FakePublisher(IResultPublisher):
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.events: list[EventEnvelope] = []

    async def publish[PayloadT: BaseModel](self, event: EventEnvelope[PayloadT]) -> None:
        if self.error:
            raise self.error
        self.events.append(event)
