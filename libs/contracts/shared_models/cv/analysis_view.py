from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from shared_models.cv.cv_data import CVData
from shared_models.messaging.common import AnalysisStatus


class CvAnalysisView(BaseModel):
    """Answer of Platform Core to the interview engine about one CV."""

    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)

    correlation_id: UUID
    status: AnalysisStatus
    cv: CVData | None = Field(default=None, repr=False, description="Set when completed. The name is left out.")
