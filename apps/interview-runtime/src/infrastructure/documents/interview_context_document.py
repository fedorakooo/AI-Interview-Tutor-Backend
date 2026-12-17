from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from shared_models.assessment import AssessmentTemplateSnapshot, CvPolicy
from shared_models.interview import CvSnapshot, InterviewLevel


# The context that a session started with. The session id is in the event around it.
class InterviewContextDocument(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    schema_version: Literal[3] = 3
    workspace_id: UUID | None = None
    template: AssessmentTemplateSnapshot
    template_version: int = Field(ge=1)
    level: InterviewLevel | None = None
    cv_policy: CvPolicy
    cv: CvSnapshot | None = Field(default=None, repr=False)
    language: str
    start_deadline: datetime | None = None
    locale: str | None = None
    source_reference: dict[str, str] | None = None
