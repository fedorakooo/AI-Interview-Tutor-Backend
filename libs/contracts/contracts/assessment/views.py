from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from contracts.assessment.evidence import EvidenceLevel


class SessionMessageView(BaseModel):
    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)

    seq: int = Field(ge=1)
    role: Literal["interviewer", "candidate"]
    text: str = Field(repr=False)
    is_skipped: bool = Field(default=False, description="The person skipped the question, and the text only says so.")


class SessionQuoteView(BaseModel):
    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)

    event_seq: int = Field(ge=1)
    start: int = Field(ge=0)
    end: int = Field(ge=1)
    text: str = Field(min_length=1, max_length=2000, repr=False)

    @model_validator(mode="after")
    def span_matches_text(self) -> "SessionQuoteView":
        if self.end <= self.start:
            raise ValueError("Quote end must be greater than start")
        if len(self.text) != self.end - self.start:
            raise ValueError("Quote text length must match the span")
        return self


class SessionEvidenceView(BaseModel):
    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)

    focus_id: str = Field(min_length=1, max_length=64)
    question_seq: int = Field(ge=1)
    answer_seq: int = Field(ge=1)
    level: EvidenceLevel
    matched_signals: list[str]
    quotes: list[SessionQuoteView] = Field(min_length=1)
    reasoning: str = Field(repr=False)
    is_assisted: bool = Field(description="The answer followed a hint.")
    is_side: bool = Field(default=False, description="The question was about another topic.")


class SessionCoverageView(BaseModel):
    model_config = ConfigDict(frozen=True)

    focus_id: str = Field(min_length=1, max_length=64)
    covered_must_cover: list[str]


class SessionResultView(BaseModel):
    """What Platform Core gets about an interview that has ended. Verdicts and scores are its own work."""

    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)

    session_id: UUID
    template_version: int = Field(ge=1)
    messages: list[SessionMessageView] = Field(repr=False)
    evidence: list[SessionEvidenceView] = Field(repr=False)
    coverage: list[SessionCoverageView]
