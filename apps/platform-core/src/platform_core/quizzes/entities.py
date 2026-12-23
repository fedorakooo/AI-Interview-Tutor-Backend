from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Final
from uuid import UUID, uuid4

from shared_models.interview import InterviewLanguage, InterviewLevel
from shared_models.messaging.quiz_events import QuizQuestionType

# The worker repeats a failed task for about 8 minutes, so a longer silence means that the task or its result is lost.
WORKER_TIMEOUT: Final = timedelta(minutes=15)
MAX_REQUESTS: Final = 2
# Every check costs money, so an answer that could not be checked can be sent again only a few times.
MAX_FAILED_CHECKS: Final = 3


class QuizStatus(StrEnum):
    GENERATING = "generating"
    READY = "ready"
    FAILED = "failed"


class QuizFailure(StrEnum):
    # The model wrote questions that break the rules.
    MALFORMED = "malformed"
    UNAVAILABLE = "unavailable"


class AttemptStatus(StrEnum):
    # The worker compares an open answer with the reference.
    CHECKING = "checking"
    # The back of a flashcard is open, and the person says how well they remembered it.
    AWAITING_RATING = "awaiting_rating"
    GRADED = "graded"
    # The answer could not be checked through our fault.
    FAILED = "failed"


class FlashcardRating(StrEnum):
    AGAIN = "again"
    GOOD = "good"
    EASY = "easy"


@dataclass(frozen=True, kw_only=True)
class QuizTopic:
    """``session_id`` and ``topic_id`` name a topic of an own interview. They are empty for a topic typed by hand."""

    title: str = field(repr=False)
    session_id: UUID | None = None
    topic_id: str | None = None
    template_id: UUID | None = None


@dataclass
class WorkerTask:
    """Waits for one result of the worker. ``due_at`` is empty when nothing is expected."""

    due_at: datetime | None = None
    requests: int = 0

    def request(self, now: datetime) -> bool:
        """Return False when the worker has had all its attempts."""
        if self.requests >= MAX_REQUESTS:
            return False
        self.requests += 1
        self.due_at = now + WORKER_TIMEOUT
        return True


@dataclass(kw_only=True)
class Quiz:
    id: UUID = field(default_factory=uuid4)
    workspace_id: UUID
    user_id: UUID
    topic: QuizTopic
    level: InterviewLevel
    language: InterviewLanguage
    question_count: int
    idempotency_key: str
    request_hash: str
    created_at: datetime
    status: QuizStatus = QuizStatus.GENERATING
    failure: QuizFailure | None = None
    task: WorkerTask = field(default_factory=WorkerTask)
    prompt_version: str | None = None
    model: str | None = None

    def finish(self, status: QuizStatus, failure: QuizFailure | None = None) -> None:
        self.status, self.failure, self.task.due_at = status, failure, None


@dataclass(frozen=True)
class Choice:
    id: str
    text: str = field(repr=False)
    is_correct: bool = field(repr=False)


@dataclass(kw_only=True)
class Question:
    """``review_at`` is the next day of a flashcard. It is empty before the first rating and for the other types."""

    id: UUID = field(default_factory=uuid4)
    quiz_id: UUID
    position: int
    type: QuizQuestionType
    prompt: str = field(repr=False)
    choices: tuple[Choice, ...] = field(default=(), repr=False)
    reference_answer: str | None = field(default=None, repr=False)
    rubric: tuple[str, ...] = field(default=(), repr=False)
    explanation: str | None = field(default=None, repr=False)
    review_at: datetime | None = None

    @property
    def correct_choice_ids(self) -> list[str]:
        return [item.id for item in self.choices if item.is_correct]


@dataclass(frozen=True, kw_only=True)
class Answer:
    """What the person sent. A flashcard needs no text, because it only opens the back."""

    choice_ids: tuple[str, ...] = ()
    text: str | None = field(default=None, repr=False)


@dataclass(frozen=True, kw_only=True)
class Grade:
    """``covered_points`` are the indexes of the points of the rubric that an open answer has."""

    score: int
    is_correct: bool
    covered_points: tuple[int, ...] = ()
    feedback: str | None = field(default=None, repr=False)


@dataclass(kw_only=True)
class Attempt:
    id: UUID = field(default_factory=uuid4)
    quiz_id: UUID
    question_id: UUID
    idempotency_key: str
    request_hash: str
    answer: Answer
    status: AttemptStatus
    created_at: datetime
    rating: FlashcardRating | None = None
    grade: Grade | None = None
    finished_at: datetime | None = None
    task: WorkerTask = field(default_factory=WorkerTask)

    def finish(self, now: datetime, grade: Grade | None) -> None:
        self.status = AttemptStatus.GRADED if grade else AttemptStatus.FAILED
        self.grade, self.finished_at, self.task.due_at = grade, now, None


@dataclass(frozen=True)
class QuestionProgress:
    """One question with its attempts from the oldest."""

    question: Question
    attempts: Sequence[Attempt]

    @property
    def latest(self) -> Attempt | None:
        return self.attempts[-1] if self.attempts else None

    @property
    def first_grade(self) -> Grade | None:
        """The result of the quiz. The later reviews of a flashcard do not change it."""
        return next((item.grade for item in self.attempts if item.grade), None)

    @property
    def is_settled(self) -> bool:
        return self.first_grade is not None or self._has_no_checks_left

    @property
    def is_revealed(self) -> bool:
        """The right answer is shown only when no answer to this question is expected any more."""
        return self._has_no_checks_left or any(
            item.status in (AttemptStatus.GRADED, AttemptStatus.AWAITING_RATING) for item in self.attempts
        )

    def accepts_answer(self, now: datetime) -> bool:
        latest = self.latest
        if latest is None:
            return True
        if self.question.type == QuizQuestionType.FLASHCARD:
            is_due = self.question.review_at is not None and self.question.review_at <= now
            return latest.status == AttemptStatus.GRADED and is_due
        return latest.status == AttemptStatus.FAILED and not self._has_no_checks_left

    @property
    def _has_no_checks_left(self) -> bool:
        return sum(item.status == AttemptStatus.FAILED for item in self.attempts) >= MAX_FAILED_CHECKS


@dataclass(frozen=True)
class QuizProgress:
    quiz: Quiz
    questions: Sequence[QuestionProgress]

    @property
    def answered(self) -> int:
        return sum(item.is_settled for item in self.questions)

    @property
    def correct(self) -> int:
        return sum(grade.is_correct for item in self.questions if (grade := item.first_grade))

    @property
    def is_finished(self) -> bool:
        return self.quiz.status == QuizStatus.READY and self.answered == len(self.questions)
