"""What Interview Runtime tells about an interview that Platform Core has created.

The events come in any order and more than once. Their ids do not change when Runtime repeats them.
"""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from shared_models.messaging.envelope import EventEnvelope


class InterviewStartedPayload(BaseModel):
    model_config = ConfigDict(frozen=True)

    session_id: UUID


class InterviewCompletedPayload(BaseModel):
    model_config = ConfigDict(frozen=True)

    session_id: UUID
    has_answers: bool = Field(
        default=True, description="False when the person ended the interview before the first answer."
    )


class InterviewAbandonedPayload(BaseModel):
    model_config = ConfigDict(frozen=True)

    session_id: UUID


class InterviewFailedPayload(BaseModel):
    model_config = ConfigDict(frozen=True)

    session_id: UUID
    error_code: str = Field(min_length=1, max_length=64)


class ModelUsageRecordedPayload(BaseModel):
    model_config = ConfigDict(frozen=True)

    session_id: UUID | None = Field(default=None, description="Empty for a call outside an interview.")
    agent: str = Field(min_length=1, max_length=64)
    provider: str = Field(min_length=1, max_length=64)
    model: str = Field(min_length=1, max_length=128)
    input_tokens: int | None = Field(default=None, ge=0, description="Empty when the provider did not report it.")
    output_tokens: int | None = Field(default=None, ge=0, description="Empty when the provider did not report it.")


class InterviewStarted(EventEnvelope[InterviewStartedPayload]):
    """The first answer is stored. ``occurred_at`` is its time, so it decides whether the start was in time."""

    event_type: Literal["interview.started"] = "interview.started"


class InterviewCompleted(EventEnvelope[InterviewCompletedPayload]):
    """The interview reached its end, or the person ended it."""

    event_type: Literal["interview.completed"] = "interview.completed"


class InterviewAbandoned(EventEnvelope[InterviewAbandonedPayload]):
    """The person answered at least once and then did nothing for too long. The interview stays charged."""

    event_type: Literal["interview.abandoned"] = "interview.abandoned"


class InterviewFailed(EventEnvelope[InterviewFailedPayload]):
    """The service could not continue the interview, so the interview is given back."""

    event_type: Literal["interview.failed"] = "interview.failed"


class ModelUsageRecorded(EventEnvelope[ModelUsageRecordedPayload]):
    """One call to one model, also when its result was not used. The event id identifies the call."""

    event_type: Literal["model_usage.recorded"] = "model_usage.recorded"
