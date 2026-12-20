from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from uuid import UUID

from ai_providers import ModelCall
from pydantic import BaseModel
from shared_models.assessment import ReportTexts, ReportTextsInput
from shared_models.messaging import EventEnvelope


@dataclass(frozen=True)
class WrittenTexts:
    texts: ReportTexts = field(repr=False)
    prompt_version: str
    model: str
    calls: tuple[ModelCall, ...]


class IReportSource(ABC):
    @abstractmethod
    async def get_input(self, assessment_id: UUID) -> ReportTextsInput:
        """Raises ReportGoneError, or a retryable ReportTextsError when Platform Core gives no answer."""


class IReportWriter(ABC):
    @abstractmethod
    async def write(self, report: ReportTextsInput) -> WrittenTexts:
        """Write the texts in the language of the interview. Raises ReportTextsError."""


class IEventPublisher(ABC):
    @abstractmethod
    async def publish[PayloadT: BaseModel](self, event: EventEnvelope[PayloadT]) -> None:
        """Return after the broker has stored the event in at least one queue."""
