from datetime import datetime
from typing import Annotated, Any, Self
from uuid import UUID

from fastapi import Header
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from shared_models.interview import InterviewLanguage, InterviewLevel
from shared_models.messaging.quiz_events import QuizQuestionType

from platform_core.assessment.public import TopicProgress
from platform_core.quizzes.answering import Answered
from platform_core.quizzes.creation import InterviewTopic, QuizOptions
from platform_core.quizzes.entities import (
    Answer,
    Attempt,
    AttemptStatus,
    FlashcardRating,
    Question,
    QuestionProgress,
    QuizFailure,
    QuizProgress,
    QuizStatus,
    QuizTopic,
)
from platform_core.quizzes.reading import QuizPage

IdempotencyKey = Annotated[
    str,
    Header(
        alias="Idempotency-Key",
        min_length=1,
        max_length=255,
        description="A new random value for every new action. A repeated request with it returns the first result.",
    ),
]
# PostgreSQL cannot store the NUL character.
TopicTitle = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=2, max_length=200, pattern=r"^[^\x00-\x1f]+$")
]
AnswerText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000, pattern=r"^[^\x00]+$")
]


class TypedTopic(BaseModel):
    """Any subject that the person wants to practise."""

    model_config = ConfigDict(extra="forbid")

    title: TopicTitle


class TopicOfInterview(BaseModel):
    """A topic of an own finished interview, usually one of ``weak_topics``."""

    model_config = ConfigDict(extra="forbid")

    session_id: UUID
    topic_id: str = Field(min_length=1, max_length=64)


class QuizRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    topic: TypedTopic | TopicOfInterview
    level: InterviewLevel
    language: InterviewLanguage
    question_count: int = Field(default=5, ge=3, le=10)

    def to_topic(self) -> InterviewTopic | str:
        if isinstance(self.topic, TypedTopic):
            return self.topic.title
        return InterviewTopic(self.topic.session_id, self.topic.topic_id)


class AnswerRequest(BaseModel):
    """``choice_ids`` for the questions with choices, ``text`` for an open question.

    A flashcard takes an empty body, or the text that the person remembered. The answer opens its back.
    """

    model_config = ConfigDict(extra="forbid")

    choice_ids: list[Annotated[str, StringConstraints(max_length=8)]] = Field(default_factory=list, max_length=6)
    text: AnswerText | None = None

    def to_answer(self) -> Answer:
        return Answer(choice_ids=tuple(self.choice_ids), text=self.text)


class RatingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rating: FlashcardRating = Field(description="The card returns in 1 day (again), 3 days (good) or 7 days (easy)")


class WeakTopicResponse(BaseModel):
    """``session_id`` and ``topic_id`` go into the request of a quiz."""

    session_id: UUID
    topic_id: str
    template_id: UUID | None
    title: str
    level: InterviewLevel
    is_recurring: bool

    @classmethod
    def from_progress(cls, topic: TopicProgress) -> Self:
        latest = topic.results[-1]
        return cls(
            session_id=latest.session_id,
            topic_id=topic.topic_id,
            template_id=topic.template_id,
            title=topic.title,
            level=InterviewLevel(latest.level),
            is_recurring=topic.is_recurring_weakness,
        )


class QuizOptionsResponse(BaseModel):
    is_available: bool = Field(description="False when no quiz is left, there is no plan, or self-training is off")
    weak_topics: list[WeakTopicResponse] = Field(description="The recurring weaknesses go first")

    @classmethod
    def from_options(cls, options: QuizOptions) -> Self:
        return cls(
            is_available=options.is_available,
            weak_topics=[WeakTopicResponse.from_progress(item) for item in options.weak_topics],
        )


class QuizTopicResponse(BaseModel):
    """The ids are empty for a topic that the person typed."""

    title: str
    session_id: UUID | None
    topic_id: str | None
    template_id: UUID | None

    @classmethod
    def from_topic(cls, topic: QuizTopic) -> Self:
        return cls.model_validate(topic, from_attributes=True)


class QuizResultResponse(BaseModel):
    """Only the first graded answer to a question counts. The result never changes a score of an interview."""

    total: int
    answered: int
    correct: int
    is_finished: bool

    @classmethod
    def from_progress(cls, progress: QuizProgress) -> Self:
        return cls(
            total=progress.quiz.question_count,
            answered=progress.answered,
            correct=progress.correct,
            is_finished=progress.is_finished,
        )


class QuizSummaryResponse(BaseModel):
    id: UUID
    status: QuizStatus = Field(description="Ask again while it is generating. A failed quiz returns to the limit")
    failure: QuizFailure | None
    topic: QuizTopicResponse
    level: InterviewLevel
    language: InterviewLanguage
    created_at: datetime
    result: QuizResultResponse

    @classmethod
    def from_progress(cls, progress: QuizProgress) -> Self:
        return cls(**_summarize(progress))


class QuizListResponse(BaseModel):
    items: list[QuizSummaryResponse]
    next_cursor: str | None

    @classmethod
    def from_page(cls, page: QuizPage) -> Self:
        return cls(items=[QuizSummaryResponse.from_progress(item) for item in page.items], next_cursor=page.next_cursor)


class ChoiceResponse(BaseModel):
    id: str
    text: str


class SolutionResponse(BaseModel):
    """What the person sees after the answer. ``reference_answer`` is the back of a flashcard."""

    correct_choice_ids: list[str]
    reference_answer: str | None
    explanation: str | None

    @classmethod
    def from_question(cls, question: Question) -> Self:
        return cls(
            correct_choice_ids=question.correct_choice_ids,
            reference_answer=question.reference_answer,
            explanation=question.explanation,
        )


class AttemptResponse(BaseModel):
    id: UUID
    status: AttemptStatus = Field(description="Ask again while an open answer is checking")
    choice_ids: list[str]
    text: str | None
    rating: FlashcardRating | None
    score: int | None = Field(description="From 0 to 10")
    is_correct: bool | None
    feedback: str | None
    missed_points: list[str] = Field(description="What a good open answer also names")
    created_at: datetime

    @classmethod
    def from_attempt(cls, attempt: Attempt, question: Question) -> Self:
        grade = attempt.grade
        covered = grade.covered_points if grade else ()
        return cls(
            id=attempt.id,
            status=attempt.status,
            choice_ids=list(attempt.answer.choice_ids),
            text=attempt.answer.text,
            rating=attempt.rating,
            score=grade.score if grade else None,
            is_correct=grade.is_correct if grade else None,
            feedback=grade.feedback if grade else None,
            missed_points=[item for index, item in enumerate(question.rubric) if index not in covered] if grade else [],
            created_at=attempt.created_at,
        )


class QuestionResponse(BaseModel):
    id: UUID
    quiz_id: UUID
    position: int
    type: QuizQuestionType
    prompt: str
    choices: list[ChoiceResponse]
    can_answer: bool
    review_at: datetime | None = Field(description="When a rated flashcard can be answered again")
    solution: SolutionResponse | None = Field(description="Empty until the answer is sent, and for a card that is due")
    attempts: list[AttemptResponse] = Field(description="From the oldest")

    @classmethod
    def from_progress(cls, progress: QuestionProgress, now: datetime) -> Self:
        question, can_answer = progress.question, progress.accepts_answer(now)
        return cls(
            id=question.id,
            quiz_id=question.quiz_id,
            position=question.position,
            type=question.type,
            prompt=question.prompt,
            choices=[ChoiceResponse(id=item.id, text=item.text) for item in question.choices],
            can_answer=can_answer,
            review_at=question.review_at,
            solution=(SolutionResponse.from_question(question) if progress.is_revealed and not can_answer else None),
            attempts=[AttemptResponse.from_attempt(item, question) for item in progress.attempts],
        )


class RecheckResponse(BaseModel):
    """An interview that shows whether the topic is better now. Without the ids the person chooses a template."""

    title: str
    topic_id: str | None
    template_id: UUID | None


class QuizResponse(QuizSummaryResponse):
    questions: list[QuestionResponse] = Field(description="Empty until the quiz is ready")
    recheck: RecheckResponse | None = Field(description="Offered when every question is answered")

    @classmethod
    def from_quiz(cls, progress: QuizProgress, now: datetime) -> Self:
        topic = progress.quiz.topic
        recheck = RecheckResponse(title=topic.title, topic_id=topic.topic_id, template_id=topic.template_id)
        return cls(
            **_summarize(progress),
            questions=[QuestionResponse.from_progress(item, now) for item in progress.questions],
            recheck=recheck if progress.is_finished else None,
        )


class AnsweredResponse(BaseModel):
    """``question`` holds the solution as soon as it may be seen."""

    attempt: AttemptResponse
    question: QuestionResponse

    @classmethod
    def from_answered(cls, answered: Answered, now: datetime) -> Self:
        return cls(
            attempt=AttemptResponse.from_attempt(answered.attempt, answered.progress.question),
            question=QuestionResponse.from_progress(answered.progress, now),
        )


class DueFlashcardResponse(BaseModel):
    """The front of a flashcard. The answer goes to the question of its quiz."""

    quiz_id: UUID
    question_id: UUID
    prompt: str
    review_at: datetime


class DueFlashcardsResponse(BaseModel):
    items: list[DueFlashcardResponse] = Field(description="At most 50, the longest waiting first")

    @classmethod
    def from_progress(cls, found: list[QuestionProgress]) -> Self:
        return cls(
            items=[
                DueFlashcardResponse(
                    quiz_id=item.question.quiz_id,
                    question_id=item.question.id,
                    prompt=item.question.prompt,
                    review_at=item.question.review_at,
                )
                for item in found
                if item.question.review_at is not None
            ]
        )


def _summarize(progress: QuizProgress) -> dict[str, Any]:
    quiz = progress.quiz
    return {
        "id": quiz.id,
        "status": quiz.status,
        "failure": quiz.failure,
        "topic": QuizTopicResponse.from_topic(quiz.topic),
        "level": quiz.level,
        "language": quiz.language,
        "created_at": quiz.created_at,
        "result": QuizResultResponse.from_progress(progress),
    }
