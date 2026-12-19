"""What AI Processing Worker reads from Platform Core to write the texts of a report, and what it returns."""

from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from shared_models.assessment.evidence import EvidenceLevel, Verdict

ReportText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class ReportEvidenceInput(BaseModel):
    """A skipped question has no quotes, because the person said nothing of their own."""

    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)

    level: EvidenceLevel
    quotes: list[str] = Field(repr=False)
    reasoning: str = Field(repr=False)
    is_assisted: bool
    is_skipped: bool


class ReportTopicInput(BaseModel):
    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)

    topic_id: str
    skill: str
    verdict: Verdict
    covered: list[str]
    missed: list[str]
    evidence: list[ReportEvidenceInput]


class ReportAnswerInput(BaseModel):
    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)

    question: str = Field(repr=False)
    answer: str = Field(repr=False)


class ReportTextsInput(BaseModel):
    """The verdicts are final. The reference answers are left out, because the report must not repeat them."""

    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)

    assessment_id: UUID
    session_id: UUID
    workspace_id: UUID
    language: str
    topics: list[ReportTopicInput] = Field(min_length=1)
    answers: list[ReportAnswerInput]


class ReportTopicText(BaseModel):
    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)

    topic_id: str = Field(min_length=1, max_length=64)
    explanation: ReportText = Field(repr=False)
    improvement: ReportText = Field(repr=False)


class ReportTexts(BaseModel):
    """Texts for the person who took the interview, with one item for every topic."""

    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)

    summary: ReportText = Field(repr=False)
    topics: list[ReportTopicText] = Field(min_length=1)
