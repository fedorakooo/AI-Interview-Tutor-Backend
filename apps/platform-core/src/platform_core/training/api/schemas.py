from datetime import datetime
from typing import Annotated, Self
from uuid import UUID

from contracts.assessment import CvPolicy
from contracts.interview import InterviewLanguage, InterviewLevel, TrainingDuration, TrainingTopic
from fastapi import Header
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from platform_core.training.application.content import CATALOGUE_DURATION, CatalogueKind, TemplateContent
from platform_core.training.application.interfaces import CatalogueEntry, Draft, DraftRequest, TemplateDetails
from platform_core.training.application.pasted_text import MAX_TEXT_LENGTH, check_text
from platform_core.training.domain.session import SessionStatus
from platform_core.training.domain.template import OrganizationTemplate, TemplateStatus, TemplateVersion

IdempotencyKey = Annotated[
    str,
    Header(
        alias="Idempotency-Key",
        min_length=1,
        max_length=255,
        description="A new random value for every new interview. A repeated request with it returns the same session.",
    ),
]


class TopicSummary(BaseModel):
    """What a participant may know before the interview. The expected answers are not here."""

    id: str
    skill: str
    required: bool
    weight: int

    @classmethod
    def from_topics(cls, topics: list[TrainingTopic]) -> list[Self]:
        return [cls.model_validate(topic, from_attributes=True) for topic in topics]


class CatalogueTemplateResponse(BaseModel):
    id: UUID
    version_id: UUID = Field(description="The id that an interview takes")
    version: int
    key: str
    kind: CatalogueKind
    title: str
    description: str
    levels: list[InterviewLevel]
    languages: list[InterviewLanguage]
    duration_minutes: TrainingDuration
    cv_policy: CvPolicy
    topics: list[TopicSummary]

    @classmethod
    def from_entry(cls, entry: CatalogueEntry, language: InterviewLanguage) -> Self:
        version, content = entry.current, entry.current.content
        # The names and the weights of the topics are the same at every level.
        snapshot = content.snapshot_for(InterviewLevel.MIDDLE, language)
        return cls(
            id=version.template_id,
            version_id=version.id,
            version=version.number,
            key=entry.key,
            kind=content.kind,
            title=content.texts[language].title,
            description=content.texts[language].description,
            levels=list(InterviewLevel),
            languages=list(InterviewLanguage),
            duration_minutes=CATALOGUE_DURATION,
            cv_policy=content.cv_policy,
            topics=TopicSummary.from_topics(snapshot.topics),
        )


class TemplateResponse(BaseModel):
    id: UUID
    status: TemplateStatus
    version_id: UUID | None = Field(description="The published version that an interview takes")
    version: int | None
    has_draft: bool = Field(description="There are changes that are not published")
    title: str
    description: str
    level: InterviewLevel
    language: InterviewLanguage
    duration_minutes: TrainingDuration
    cv_policy: CvPolicy
    topics: list[TopicSummary]
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_details(cls, details: TemplateDetails) -> Self:
        """Describe the published version. Only a template that has none yet is described by its draft."""
        template, current = details.template, details.current
        content = current.content if current else template.get_draft()
        return cls(
            id=template.id,
            status=template.status,
            version_id=current.id if current else None,
            version=current.number if current else None,
            has_draft=template.draft is not None,
            title=content.title,
            description=content.description,
            level=content.template.level,
            language=content.template.language,
            duration_minutes=content.template.duration_minutes,
            cv_policy=content.template.cv_policy,
            topics=TopicSummary.from_topics(content.template.topics),
            created_at=template.created_at,
            updated_at=template.updated_at,
        )


class DraftResponse(BaseModel):
    template_id: UUID
    needs_review: bool = Field(description="A model wrote the draft. Save it after a check, then it can be published")
    content: TemplateContent
    updated_at: datetime

    @classmethod
    def from_template(cls, template: OrganizationTemplate[TemplateContent]) -> Self:
        return cls(
            template_id=template.id,
            needs_review=template.draft_needs_review,
            content=template.get_draft(),
            updated_at=template.updated_at,
        )


class VersionResponse(BaseModel):
    id: UUID
    template_id: UUID
    number: int
    content: TemplateContent
    published_at: datetime

    @classmethod
    def from_version(cls, version: TemplateVersion[TemplateContent]) -> Self:
        return cls(
            id=version.id,
            template_id=version.template_id,
            number=version.number,
            content=version.content,
            published_at=version.published_at,
        )


class TemplateFromTextRequest(BaseModel):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_TEXT_LENGTH)]
    level: InterviewLevel
    language: InterviewLanguage
    duration_minutes: TrainingDuration | None = Field(default=None, description="Without it, the model proposes one")

    def to_request(self) -> DraftRequest:
        return DraftRequest(self.text, self.level, self.language, self.duration_minutes)


class InterviewDraftRequest(BaseModel):
    text: str = Field(repr=False, description=f"The description of a job, up to {MAX_TEXT_LENGTH} characters")
    level: InterviewLevel
    language: InterviewLanguage

    def to_request(self) -> DraftRequest:
        return DraftRequest(check_text(self.text), self.level, self.language, CATALOGUE_DURATION)


class InterviewDraftResponse(BaseModel):
    id: UUID
    title: str
    level: InterviewLevel
    language: InterviewLanguage
    duration_minutes: TrainingDuration
    cv_policy: CvPolicy
    topics: list[TopicSummary]
    expires_at: datetime

    @classmethod
    def from_draft(cls, draft: Draft) -> Self:
        template = draft.content.template
        return cls(
            id=draft.id,
            title=draft.content.title,
            level=template.level,
            language=template.language,
            duration_minutes=template.duration_minutes,
            cv_policy=template.cv_policy,
            topics=TopicSummary.from_topics(template.topics),
            expires_at=draft.expires_at,
        )


class SessionFromDraftRequest(BaseModel):
    """An unknown field is an error, so nobody can think that their own topics or questions were accepted."""

    model_config = ConfigDict(extra="forbid")

    topic_ids: list[str] = Field(min_length=1, max_length=10, description="The topics of the draft to keep")
    cv_id: UUID | None = Field(default=None, description="CvResponse.id of the CV to attach to this interview.")


class SessionRequest(BaseModel):
    """A system template needs ``level`` and ``language``. A template of an organization already has them."""

    template_version_id: UUID
    level: InterviewLevel | None = None
    language: InterviewLanguage | None = None
    cv_id: UUID | None = Field(default=None, description="CvResponse.id of the CV to attach to this interview.")


class SessionResponse(BaseModel):
    id: UUID
    status: SessionStatus
    title: str
    template_version_id: UUID | None
    created_at: datetime
    start_deadline: datetime


class ConnectionTokenResponse(BaseModel):
    token: str = Field(repr=False)
    expires_at: datetime
