from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field

from shared_models.interview.report import InterviewReport


class InterviewSessionStatus(StrEnum):
    ACTIVE = "active"
    COMPLETED = "completed"
    SUSPENDED = "suspended"
    FAILED = "failed"


class InterviewSessionDocument(BaseModel):
    session_id: str
    user_id: str
    status: InterviewSessionStatus
    started_at: datetime
    completed_at: datetime | None = None
    overall_stage: str
    message_count: int = 0
    report: InterviewReport | None = None
    cv_correlation_id: str | None = None
    instance_id: str | None = None
    interview_mode: str = "mixed"
    company_preset: str | None = None
    role_track: str | None = None
    transcript: list[dict] = Field(default_factory=list)


InterviewSessionStatusLiteral = Literal["active", "completed", "suspended", "failed"]
