from typing import Final, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from shared_models.assessment.contracts import AssessmentTemplateSnapshot, CvPolicy
from shared_models.interview.template import InterviewLevel, TrainingTemplateSnapshot

INTERVIEW_CONTEXT_SCHEMA_VERSION: Final = 3
# Purpose of the connection token of a session. A token holds only it, the session id and the expiry (ADR-0004).
INTERVIEW_SESSION_AUDIENCE = "interview-session"


class CvSnapshotExperience(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    role: str | None = Field(default=None, max_length=256)
    company: str | None = Field(default=None, max_length=256)
    technologies: list[str] = Field(default_factory=list)


class CvSnapshot(BaseModel):
    """The part of a CV that an interview needs.

    It has no place for a name or contacts, and an unknown field is an error, so they cannot get in by mistake.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    specialization: str | None = Field(default=None, max_length=256)
    skills: list[str] = Field(default_factory=list)
    experience: list[CvSnapshotExperience] = Field(default_factory=list)


class InterviewContext(BaseModel):
    """Immutable context of one interview session, which Platform Core hands to Interview Runtime.

    It does not tell whether the session is personal or corporate.
    """

    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)

    schema_version: Literal[3] = INTERVIEW_CONTEXT_SCHEMA_VERSION
    session_id: UUID
    workspace_id: UUID
    # TEMP(step-5.12): only TrainingTemplateSnapshot stays. The required fields differ, so one is never read as the other.
    template: TrainingTemplateSnapshot | AssessmentTemplateSnapshot
    template_version: int = Field(ge=1)
    level: InterviewLevel | None = None
    cv_policy: CvPolicy
    cv: CvSnapshot | None = Field(default=None, repr=False)
    language: str = Field(
        pattern=r"^[a-z]{2,3}(-[A-Za-z]{2,4})?$",
        description="Language of the interview. It wins over the language of the template.",
    )
    start_deadline: AwareDatetime
    locale: str | None = Field(default=None, max_length=35, description="Locale of the participant, such as en-GB.")

    @model_validator(mode="after")
    def cv_matches_policy(self) -> Self:
        if self.cv_policy != self.template.cv_policy:
            raise ValueError("Context cv_policy must match the template cv_policy")
        if self.cv_policy == CvPolicy.REQUIRED and self.cv is None:
            raise ValueError("cv is required when cv_policy is required")
        if self.cv_policy == CvPolicy.NONE and self.cv is not None:
            raise ValueError("cv must be empty when cv_policy is none")
        return self
