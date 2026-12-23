from collections.abc import Sequence
from enum import StrEnum
from typing import Annotated, Protocol, Self

from pydantic import BaseModel, Field, StringConstraints, model_validator

FOCUS_ID_PATTERN = r"^[a-z0-9][a-z0-9_-]{0,63}$"
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]


class AssessmentMode(StrEnum):
    TECHNICAL = "technical"
    BEHAVIORAL = "behavioral"
    MIXED = "mixed"


class CvPolicy(StrEnum):
    REQUIRED = "required"
    OPTIONAL = "optional"
    NONE = "none"


class FocusMethod(StrEnum):
    QUESTIONS = "questions"
    PROBE = "probe"
    STAR = "star"


class TopicDetails(BaseModel):
    """What the interviewer looks for in one topic. The id is stable across template versions."""

    id: str = Field(pattern=FOCUS_ID_PATTERN)
    what_to_learn: str = Field(default="", max_length=1000)
    method: FocusMethod = FocusMethod.QUESTIONS
    strong_signals: list[ShortText] = Field(default_factory=list, max_length=10)
    weak_signals: list[ShortText] = Field(default_factory=list, max_length=10)
    must_cover: list[ShortText] = Field(default_factory=list, max_length=10)
    min_evidence: int = Field(default=1, ge=1, le=5)
    max_questions: int = Field(default=3, ge=1, le=10)

    @model_validator(mode="after")
    def evidence_fits_question_budget(self) -> Self:
        if self.min_evidence > self.max_questions:
            raise ValueError("min_evidence must not exceed max_questions")
        return self


class CustomQuestion(BaseModel):
    focus_id: str = Field(pattern=FOCUS_ID_PATTERN)
    text: str = Field(min_length=1, max_length=1000)
    reference_answer: str | None = Field(default=None, max_length=2000)
    required: bool = False


class WeightedTopic(Protocol):
    id: str
    required: bool
    weight: int


def check_topics(topics: Sequence[WeightedTopic], custom_questions: Sequence[CustomQuestion]) -> None:
    if sum(topic.weight for topic in topics) != 100:
        raise ValueError("Topic weights must total 100")
    if not any(topic.required for topic in topics):
        raise ValueError("At least one topic must be required")
    ids = [topic.id for topic in topics]
    if len(set(ids)) != len(ids):
        raise ValueError("Topic ids must be unique")
    if unknown := {question.focus_id for question in custom_questions} - set(ids):
        raise ValueError(f"Custom questions reference unknown focus ids: {sorted(unknown)}")
