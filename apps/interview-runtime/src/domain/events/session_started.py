from dataclasses import dataclass

from src.domain.events.session_event_base import SessionEventBase
from src.domain.value_objects.interview_context import InterviewContext


@dataclass(frozen=True, kw_only=True)
class SessionStarted(SessionEventBase):
    template_version: int
    cv_attached: bool
    # Empty only in journals written before the context was stored.
    context: InterviewContext | None = None
