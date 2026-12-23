from typing import Literal

from pydantic import BaseModel, Field
from shared_models.assessment import AssessmentMode, CvPolicy, FocusMethod


class FocusAreaDocument(BaseModel):
    id: str
    skill: str
    required: bool
    weight: int
    expected_level: str
    guidance: str = ""
    what_to_learn: str = ""
    method: FocusMethod
    strong_signals: list[str] = Field(default_factory=list)
    weak_signals: list[str] = Field(default_factory=list)
    must_cover: list[str] = Field(default_factory=list)
    min_evidence: int
    max_questions: int


class CustomQuestionDocument(BaseModel):
    focus_id: str
    text: str
    reference_answer: str | None = None
    required: bool = False


# Journals live longer than the code. The older ones have more fields here, and nothing reads those.
class InterviewTemplateDocument(BaseModel):
    schema_version: Literal[2] = 2
    mode: AssessmentMode
    question_count: int
    duration_minutes: int
    criteria: list[FocusAreaDocument]
    skip: list[str] = Field(default_factory=list)
    custom_questions: list[CustomQuestionDocument] = Field(default_factory=list)
    language: str
    cv_policy: CvPolicy
