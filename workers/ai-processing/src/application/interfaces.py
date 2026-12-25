from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from uuid import UUID

from ai_providers import ModelCall
from contracts.assessment import ReportTexts, ReportTextsInput
from contracts.messaging import (
    CoveredPoint,
    EventEnvelope,
    GeneratedQuestion,
    QuizAnswerInput,
    QuizInput,
    TextTaskInput,
)
from pydantic import BaseModel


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


@dataclass(frozen=True)
class WrittenQuiz:
    questions: list[GeneratedQuestion] = field(repr=False)
    prompt_version: str
    model: str
    calls: tuple[ModelCall, ...]


@dataclass(frozen=True)
class CheckedAnswer:
    covered: list[CoveredPoint] = field(repr=False)
    false_statements: list[str] = field(repr=False)
    feedback: str = field(repr=False)
    prompt_version: str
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


class IQuizSource(ABC):
    """Both methods raise TaskGoneError, or a retryable WritingError when Platform Core gives no answer."""

    @abstractmethod
    async def get_quiz(self, quiz_id: UUID) -> QuizInput: ...

    @abstractmethod
    async def get_answer(self, attempt_id: UUID) -> QuizAnswerInput: ...


class IQuizWriter(ABC):
    @abstractmethod
    async def write(self, quiz: QuizInput) -> WrittenQuiz:
        """Raises WritingError. Core checks the rules of the questions."""


class IAnswerChecker(ABC):
    @abstractmethod
    async def check(self, given: QuizAnswerInput) -> CheckedAnswer:
        """Find the points of the rubric that the answer covers and its false statements. Raises WritingError."""


class IEventPublisher(ABC):
    @abstractmethod
    async def publish[PayloadT: BaseModel](self, event: EventEnvelope[PayloadT]) -> None:
        """Return after the broker has stored the event in at least one queue."""
