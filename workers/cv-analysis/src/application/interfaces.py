from abc import ABC, abstractmethod

from pydantic import BaseModel
from shared_models.cv import CVData
from shared_models.messaging import EventEnvelope

from src.domain.pdf import PdfText


class ICVAnalyzer(ABC):
    @abstractmethod
    async def analyze(self, content: str, operation_id: str) -> CVData:
        """Extract the CV data from the text of a resume.

        Raises ``LLMRateLimitError`` when a limit of the provider is reached, ``TransientAnalysisError`` when the
        provider does not answer, and ``LLMParseError`` when there is no valid CV data for any other reason.
        """


class IFileStorage(ABC):
    @abstractmethod
    async def read(self, key: str) -> bytes:
        """Raises ``FileMissingError`` when there is no such file, and ``S3DownloadError`` for other failures."""


class IPdfReader(ABC):
    @abstractmethod
    def read(self, data: bytes) -> PdfText:
        """Blocks the thread. Raises ``InvalidPDFError`` for a damaged file and ``ExtractionFailedError``."""


class IResultPublisher(ABC):
    @abstractmethod
    async def publish[PayloadT: BaseModel](self, event: EventEnvelope[PayloadT]) -> None:
        """Return after the broker has stored the event in at least one queue."""
