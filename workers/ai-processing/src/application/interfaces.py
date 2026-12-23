from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from uuid import UUID

from ai_providers import ModelCall
from pydantic import BaseModel
from shared_models.assessment import ReportTexts, ReportTextsInput
from shared_models.messaging import EventEnvelope, TextTaskInput


@dataclass(frozen=True)
class WrittenTexts:
    texts: ReportTexts = field(repr=False)
    prompt_version: str
    model: str
    calls: tuple[ModelCall, ...]


@dataclass(frozen=True)
class WrittenText:
    text: str = field(repr=False)
    model: str
    calls: tuple[ModelCall, ...]


class ITaskHandler[TaskT: BaseModel](ABC):
    @abstractmethod
    async def __call__(self, task: TaskT, *, is_last_attempt: bool) -> None:
        """Raises the error when the task can be repeated. The failure is published only when it is final."""


class IReportSource(ABC):
    @abstractmethod
    async def get_input(self, assessment_id: UUID) -> ReportTextsInput:
        """Raises TaskGoneError, or a retryable WritingError when Platform Core gives no answer."""


class IReportWriter(ABC):
    @abstractmethod
    async def write(self, report: ReportTextsInput) -> WrittenTexts:
        """Write the texts in the language of the interview. Raises WritingError."""


class ITextSource(ABC):
    @abstractmethod
    async def get_text_task(self, task_id: UUID) -> TextTaskInput:
        """Raises TaskGoneError, or a retryable WritingError when Platform Core gives no answer."""


class ITextWriter(ABC):
    @abstractmethod
    async def write(self, task: TextTaskInput) -> WrittenText:
        """Raises WritingError."""


class IEventPublisher(ABC):
    @abstractmethod
    async def publish[PayloadT: BaseModel](self, event: EventEnvelope[PayloadT]) -> None:
        """Return after the broker has stored the event in at least one queue."""
