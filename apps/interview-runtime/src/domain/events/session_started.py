from dataclasses import dataclass

from src.domain.events.session_event_base import SessionEventBase


@dataclass(frozen=True, kw_only=True)
class SessionStarted(SessionEventBase):
    template_version: int
    cv_attached: bool
