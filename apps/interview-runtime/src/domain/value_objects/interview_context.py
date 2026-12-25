from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID

from src.domain.enums.cv_policy import CvPolicy
from src.domain.enums.interview_level import InterviewLevel
from src.domain.exceptions.invalid_value_errors import InvalidDomainValueError
from src.domain.value_objects.candidate_cv import CandidateCv
from src.domain.value_objects.interview_template import InterviewTemplate


@dataclass(frozen=True, kw_only=True)
class InterviewContext:
    session_id: UUID
    workspace_id: UUID
    template: InterviewTemplate
    template_version: int
    cv_policy: CvPolicy
    language: str
    level: InterviewLevel | None = None
    cv: CandidateCv | None = field(default=None, repr=False)
    start_deadline: datetime | None = None
    locale: str | None = None

    def __post_init__(self) -> None:
        if self.cv_policy != self.template.cv_policy:
            raise InvalidDomainValueError("Context cv_policy must match the template cv_policy")
        if self.language != self.template.language:
            raise InvalidDomainValueError("Context language must match the template language")
        if self.cv_policy == CvPolicy.REQUIRED and self.cv is None:
            raise InvalidDomainValueError("A CV is required when cv_policy is required")
