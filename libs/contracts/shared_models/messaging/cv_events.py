from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from shared_models.cv.cv_data import CVData
from shared_models.messaging.common import ExtractionMetadata
from shared_models.messaging.envelope import EventEnvelope


class CvAnalysisCompletedPayload(BaseModel):
    """The only event payload with personal data, because the worker has no storage of its own.

    Every queue that receives it deletes its messages after 7 days. Never log the payload.
    """

    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)

    correlation_id: UUID = Field(description="The CV from CVAnalysisJobMessage.correlation_id.")
    cv: CVData = Field(repr=False)
    extraction_metadata: ExtractionMetadata


class CvAnalysisFailedPayload(BaseModel):
    model_config = ConfigDict(frozen=True)

    correlation_id: UUID = Field(description="The CV from CVAnalysisJobMessage.correlation_id.")
    error_code: str = Field(min_length=1, max_length=64)


class CvAnalysisCompleted(EventEnvelope[CvAnalysisCompletedPayload]):
    """The CV is analyzed. A consumer keeps the first result and ignores later ones."""

    event_type: Literal["cv_analysis.completed"] = "cv_analysis.completed"


class CvAnalysisFailed(EventEnvelope[CvAnalysisFailedPayload]):
    """The analysis is given up after its retries. A completed CV stays completed."""

    event_type: Literal["cv_analysis.failed"] = "cv_analysis.failed"
