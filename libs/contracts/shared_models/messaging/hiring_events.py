"""TEMP(step-5.12): events of the old hiring flow."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from shared_models.messaging.envelope import EventEnvelope


class CandidateAssessmentCompletedPayload(BaseModel):
    """Holds only identifiers. The consumer finds out itself whom to notify."""

    model_config = ConfigDict(frozen=True)

    organization_id: UUID
    attempt_id: UUID


class CandidateAssessmentCompleted(EventEnvelope[CandidateAssessmentCompletedPayload]):
    """A candidate has finished the interview and the employer can open the report."""

    event_type: Literal["candidate_assessment.completed"] = "candidate_assessment.completed"
