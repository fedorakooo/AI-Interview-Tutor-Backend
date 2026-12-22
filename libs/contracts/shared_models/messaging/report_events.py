"""The work of AI Processing Worker for Platform Core."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from shared_models.assessment.report_texts import ReportTexts
from shared_models.messaging.envelope import EventEnvelope


class ReportTextsRequested(BaseModel):
    """A task for the worker. It reads everything else from the internal API of Platform Core."""

    model_config = ConfigDict(frozen=True)

    assessment_id: UUID


class ReportTextsCompletedPayload(BaseModel):
    """Holds texts about a person, as the result of a CV analysis does, because the worker has no storage.

    Every queue that receives it deletes its messages after 7 days. Never log the payload.
    """

    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)

    assessment_id: UUID
    texts: ReportTexts = Field(repr=False)
    prompt_version: str = Field(min_length=1, max_length=64)
    model: str = Field(min_length=1, max_length=200, description="The provider and the model that wrote the texts.")


class ReportTextsFailedPayload(BaseModel):
    model_config = ConfigDict(frozen=True)

    assessment_id: UUID
    error_code: str = Field(min_length=1, max_length=64)


class ReportTextsCompleted(EventEnvelope[ReportTextsCompletedPayload]):
    """The texts are written. Platform Core checks them before it shows them."""

    model_config = ConfigDict(hide_input_in_errors=True)

    event_type: Literal["report_texts.completed"] = "report_texts.completed"


class ReportTextsFailed(EventEnvelope[ReportTextsFailedPayload]):
    """The worker has given up after its retries."""

    event_type: Literal["report_texts.failed"] = "report_texts.failed"
