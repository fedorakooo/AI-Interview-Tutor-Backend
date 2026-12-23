"""What Assessment tells the other modules and the extensions of this process."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from shared_models.messaging.envelope import EventEnvelope


class InterviewReportReadyPayload(BaseModel):
    model_config = ConfigDict(frozen=True)

    assessment_id: UUID
    session_id: UUID


class InterviewReportReady(EventEnvelope[InterviewReportReadyPayload]):
    """The report is finished, with or without the texts of a model. Better texts that come later send no event."""

    event_type: Literal["interview_report.ready"] = "interview_report.ready"
