from collections.abc import Iterable
from datetime import datetime
from typing import Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from shared_models.interview import InterviewLevel

from platform_core.knowledge.entities import Change, EvidenceSource, Gap, Result, Skill


class SkillEvidenceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    session_id: UUID
    topic_id: str
    title: str
    result: Result
    is_assisted: bool
    source: EvidenceSource
    interview_level: InterviewLevel
    checked_at: datetime


class SkillResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    key: str
    name: str
    level: Result
    score: int | None = Field(description="0 to 100. Empty while no interview has given a verdict")
    change: Change | None = Field(description="The latest interview against the one before it. Empty after only one")
    gap: Gap | None = Field(description="Why the skill needs another check. Empty when it needs none")
    checked_at: datetime | None = Field(description="The latest interview with a verdict")
    is_outdated: bool
    evidence: list[SkillEvidenceResponse] = Field(description="From the oldest interview to the latest")


class KnowledgeProfileResponse(BaseModel):
    skills: list[SkillResponse]

    @classmethod
    def from_skills(cls, skills: Iterable[Skill]) -> Self:
        return cls(skills=[SkillResponse.model_validate(item) for item in skills])
