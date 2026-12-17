from enum import StrEnum
from typing import Annotated, Final, Literal, Self, get_args

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from shared_models.assessment.contracts import (
    AssessmentMode,
    CustomQuestion,
    CvPolicy,
    ShortText,
    TopicDetails,
    check_topics,
)

TRAINING_TEMPLATE_SCHEMA_VERSION: Final = 3
TrainingDuration = Literal[15, 30, 45, 60]
TRAINING_DURATIONS: tuple[int, ...] = get_args(TrainingDuration)
MAX_TOPICS = 10
MAX_QUESTIONS = 30


class InterviewLevel(StrEnum):
    JUNIOR = "junior"
    MIDDLE = "middle"
    SENIOR = "senior"


class InterviewLanguage(StrEnum):
    EN = "en"
    RU = "ru"


class TrainingTopic(TopicDetails):
    """One topic of a training. The expectations describe the level of the whole template."""

    skill: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    required: bool = Field(description="Without a verdict for a required topic, the report has no overall score.")
    weight: int = Field(ge=1, le=100)
    guidance: str = Field(default="", max_length=1000)


class TrainingTemplateSnapshot(BaseModel):
    """What one training asks about, for one level and in one language.

    It follows version 2, which is AssessmentTemplateSnapshot. It has no red flags, and the number of attempts belongs
    to an assignment.
    """

    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)

    schema_version: Literal[3] = TRAINING_TEMPLATE_SCHEMA_VERSION
    level: InterviewLevel
    language: InterviewLanguage
    duration_minutes: TrainingDuration
    mode: AssessmentMode
    question_count: int = Field(ge=1, le=MAX_QUESTIONS)
    topics: list[TrainingTopic] = Field(min_length=1, max_length=MAX_TOPICS)
    skip: list[ShortText] = Field(default_factory=list, max_length=20, description="What the interview must not ask.")
    custom_questions: list[CustomQuestion] = Field(default_factory=list, max_length=20)
    cv_policy: CvPolicy = CvPolicy.OPTIONAL

    @model_validator(mode="after")
    def topics_are_consistent(self) -> Self:
        check_topics(self.topics, self.custom_questions)
        return self
