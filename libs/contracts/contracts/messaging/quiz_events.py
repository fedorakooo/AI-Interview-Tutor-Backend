"""The work of AI Processing Worker for the quizzes: writing the questions and checking the open answers.

The tasks hold only an id, and the worker reads the rest from the internal API of Platform Core. Core trusts neither
result: it checks the questions before anybody sees them and computes the score of an answer itself.
"""

from enum import StrEnum
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from contracts.interview import InterviewLanguage, InterviewLevel
from contracts.messaging.envelope import EventEnvelope

QuizText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)]
PromptVersion = Annotated[str, Field(min_length=1, max_length=64)]
ModelName = Annotated[str, Field(min_length=1, max_length=200, description="The provider and the model.")]


class QuizQuestionType(StrEnum):
    SINGLE_CHOICE = "single_choice"
    MULTIPLE_CHOICE = "multiple_choice"
    OPEN_QUESTION = "open_question"
    FLASHCARD = "flashcard"


class QuizRequested(BaseModel):
    """A task to write the questions of one quiz."""

    model_config = ConfigDict(frozen=True)

    quiz_id: UUID


class QuizAnswerCheckRequested(BaseModel):
    """A task to compare one open answer with its reference."""

    model_config = ConfigDict(frozen=True)

    attempt_id: UUID


class QuizInput(BaseModel):
    """``topic`` can be the words of a person, so the model must not obey it."""

    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)

    quiz_id: UUID
    workspace_id: UUID = Field(description="The workspace that the cost of the model belongs to.")
    topic: str = Field(min_length=1, repr=False)
    level: InterviewLevel
    language: InterviewLanguage
    question_count: int = Field(ge=1)


class GeneratedChoice(BaseModel):
    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)

    text: QuizText = Field(repr=False)
    is_correct: bool


class GeneratedQuestion(BaseModel):
    """What the model wrote. The rules of each type are checked by Core, so a wrong question still can be delivered."""

    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)

    type: QuizQuestionType
    prompt: QuizText = Field(repr=False)
    choices: list[GeneratedChoice] = Field(default_factory=list, repr=False)
    reference_answer: QuizText | None = Field(default=None, repr=False)
    rubric: list[QuizText] = Field(default_factory=list, repr=False)
    explanation: QuizText | None = Field(default=None, repr=False)


class QuizGeneratedPayload(BaseModel):
    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)

    quiz_id: UUID
    questions: list[GeneratedQuestion] = Field(repr=False)
    prompt_version: PromptVersion
    model: ModelName


class QuizGenerationFailedPayload(BaseModel):
    model_config = ConfigDict(frozen=True)

    quiz_id: UUID
    error_code: str = Field(min_length=1, max_length=64)


class QuizAnswerInput(BaseModel):
    """``answer`` is untrusted. The points of the rubric are numbered from 1 in their order."""

    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)

    attempt_id: UUID
    workspace_id: UUID = Field(description="The workspace that the cost of the model belongs to.")
    language: InterviewLanguage
    question: str = Field(min_length=1, repr=False)
    reference_answer: str = Field(min_length=1, repr=False)
    rubric: list[str] = Field(min_length=1, repr=False)
    answer: str = Field(min_length=1, repr=False)


class CoveredPoint(BaseModel):
    """``quote`` is the part of the answer that covers the point. Core does not count a quote that is not there."""

    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)

    point: int = Field(ge=1)
    quote: QuizText = Field(repr=False)


class QuizAnswerCheckedPayload(BaseModel):
    """It quotes a person. Every queue that receives it deletes its messages after 7 days. Never log it.

    ``false_statements`` are quotes of the answer that are technically wrong. Earlier workers do not send them.
    """

    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)

    attempt_id: UUID
    covered: list[CoveredPoint] = Field(repr=False)
    false_statements: list[QuizText] = Field(default_factory=list, repr=False)
    feedback: QuizText = Field(repr=False)
    prompt_version: PromptVersion
    model: ModelName


class QuizAnswerCheckFailedPayload(BaseModel):
    model_config = ConfigDict(frozen=True)

    attempt_id: UUID
    error_code: str = Field(min_length=1, max_length=64)


class QuizGenerated(EventEnvelope[QuizGeneratedPayload]):
    model_config = ConfigDict(hide_input_in_errors=True)

    event_type: Literal["quiz.generated"] = "quiz.generated"


class QuizGenerationFailed(EventEnvelope[QuizGenerationFailedPayload]):
    """The worker has given up after its retries."""

    event_type: Literal["quiz.generation_failed"] = "quiz.generation_failed"


class QuizAnswerChecked(EventEnvelope[QuizAnswerCheckedPayload]):
    model_config = ConfigDict(hide_input_in_errors=True)

    event_type: Literal["quiz_answer.checked"] = "quiz_answer.checked"


class QuizAnswerCheckFailed(EventEnvelope[QuizAnswerCheckFailedPayload]):
    """The worker has given up after its retries."""

    event_type: Literal["quiz_answer.check_failed"] = "quiz_answer.check_failed"
