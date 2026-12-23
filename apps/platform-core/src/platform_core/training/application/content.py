"""The stored content of the templates. Both kinds give the same snapshot for an interview."""

import re
from collections.abc import Iterable
from enum import StrEnum
from typing import Annotated, Final, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from shared_models.assessment import AssessmentMode, CvPolicy, FocusMethod
from shared_models.interview import (
    InterviewLanguage,
    InterviewLevel,
    TrainingDuration,
    TrainingTemplateSnapshot,
    TrainingTopic,
)

from platform_core.training.domain.errors import (
    EvidenceDoesNotFitError,
    TemplateChoiceFixedError,
    TemplateChoiceRequiredError,
)

# PostgreSQL refuses this character in JSONB. An escaped backslash before "u0000" is ordinary text.
NUL_IN_JSON = re.compile(r"(?<!\\)(?:\\\\)*\\u0000")

CATALOGUE_DURATION: Final[TrainingDuration] = 30

Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Description = Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)]


class TemplateContent(BaseModel):
    """The template of an organization: one level, one language and one duration."""

    model_config = ConfigDict(frozen=True)

    title: Title
    description: Description = ""
    template: TrainingTemplateSnapshot

    @model_validator(mode="after")
    def can_be_stored(self) -> Self:
        if NUL_IN_JSON.search(self.model_dump_json()):
            raise ValueError("The NUL character is not allowed")
        return self

    def title_in(self, language: InterviewLanguage) -> str:
        return self.title

    def snapshot_for(
        self, level: InterviewLevel | None, language: InterviewLanguage | None
    ) -> TrainingTemplateSnapshot:
        if level not in {None, self.template.level} or language not in {None, self.template.language}:
            raise TemplateChoiceFixedError()
        return self.template


def required_evidence(topics: Iterable[TrainingTopic]) -> int:
    return sum(topic.min_evidence for topic in topics if topic.required)


def check_evidence_fits(template: TrainingTemplateSnapshot) -> None:
    """Not a validator of the snapshot, because templates and sessions from before this rule must still load."""
    needed = required_evidence(template.topics)
    if needed > template.question_count:
        raise EvidenceDoesNotFitError(needed, template.question_count)


class CatalogueKind(StrEnum):
    SPECIALITY = "speciality"
    TECHNOLOGY = "technology"


class _CatalogueModel(BaseModel):
    """A typo in a file of the catalogue is an error."""

    model_config = ConfigDict(frozen=True, extra="forbid")


class Expectations(_CatalogueModel):
    """What a person of one level should show in one topic."""

    guidance: str = Field(min_length=1)
    must_cover: list[str] = Field(min_length=1)
    strong_signals: list[str] = Field(min_length=1)
    weak_signals: list[str] = Field(min_length=1)


class CatalogueTopicText(_CatalogueModel):
    skill: str
    what_to_learn: str = Field(min_length=1)
    levels: dict[InterviewLevel, Expectations]


class CatalogueTopic(_CatalogueModel):
    """The id has no hyphen, because a topic from the description of a job always has one."""

    id: str = Field(pattern=r"^[a-z0-9][a-z0-9_]{0,63}$")
    required: bool
    weight: int
    method: FocusMethod = FocusMethod.QUESTIONS
    min_evidence: int = 1
    max_questions: int = 3
    texts: dict[InterviewLanguage, CatalogueTopicText]


class CatalogueText(_CatalogueModel):
    title: Title
    description: Description = Field(min_length=1)


class CatalogueTemplate(_CatalogueModel):
    """A system template. It describes what is expected at every level, in every language of the interview."""

    kind: CatalogueKind
    mode: AssessmentMode
    question_count: int
    cv_policy: CvPolicy = CvPolicy.OPTIONAL
    texts: dict[InterviewLanguage, CatalogueText]
    topics: list[CatalogueTopic]

    @model_validator(mode="after")
    def every_choice_gives_a_template(self) -> Self:
        if self.texts.keys() != set(InterviewLanguage):
            raise ValueError("The title is needed in every language")
        for topic in self.topics:
            if topic.texts.keys() != set(InterviewLanguage):
                raise ValueError(f"The topic {topic.id} is needed in every language")
            if any(text.levels.keys() != set(InterviewLevel) for text in topic.texts.values()):
                raise ValueError(f"The topic {topic.id} needs the expectations of every level")
        for level in InterviewLevel:
            for language in InterviewLanguage:
                self.snapshot_for(level, language)
        return self

    def title_in(self, language: InterviewLanguage) -> str:
        return self.texts[language].title

    def snapshot_for(
        self, level: InterviewLevel | None, language: InterviewLanguage | None
    ) -> TrainingTemplateSnapshot:
        if level is None or language is None:
            raise TemplateChoiceRequiredError()
        return TrainingTemplateSnapshot(
            level=level,
            language=language,
            duration_minutes=CATALOGUE_DURATION,
            mode=self.mode,
            question_count=self.question_count,
            topics=[_to_topic(topic, topic.texts[language], level) for topic in self.topics],
            cv_policy=self.cv_policy,
        )


def _to_topic(topic: CatalogueTopic, text: CatalogueTopicText, level: InterviewLevel) -> TrainingTopic:
    expected = text.levels[level]
    return TrainingTopic(
        id=topic.id,
        skill=text.skill,
        required=topic.required,
        weight=topic.weight,
        what_to_learn=text.what_to_learn,
        guidance=expected.guidance,
        method=topic.method,
        strong_signals=expected.strong_signals,
        weak_signals=expected.weak_signals,
        must_cover=expected.must_cover,
        min_evidence=topic.min_evidence,
        max_questions=topic.max_questions,
    )


class CatalogueFile(_CatalogueModel):
    """One file of the catalogue. A change of its content needs the next ``version``."""

    key: str = Field(pattern=r"^[a-z0-9][a-z0-9_]{0,63}$")
    version: int = Field(ge=1)
    template: CatalogueTemplate
