"""What Training tells the other modules and the extensions of this process."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from shared_models.messaging.envelope import EventEnvelope

from platform_core.training.domain.session import SessionStatus


class InterviewSessionEndedPayload(BaseModel):
    """``source_kind`` and ``source_id`` are empty when the person started the interview alone."""

    model_config = ConfigDict(frozen=True)

    session_id: UUID
    status: SessionStatus
    source_kind: str | None = None
    source_id: UUID | None = None


class InterviewSessionEnded(EventEnvelope[InterviewSessionEndedPayload]):
    """The session has its final status, and the interview is given back if it had to be.

    Unlike the events of Interview Runtime, it comes after Core has stored all this. The report comes later. A session
    that expired before its start sends no event.
    """

    event_type: Literal["interview_session.ended"] = "interview_session.ended"
