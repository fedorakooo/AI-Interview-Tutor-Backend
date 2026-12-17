from dataclasses import dataclass

from src.domain.events.core_event_base import CoreEventBase


@dataclass(frozen=True, kw_only=True)
class InterviewFailed(CoreEventBase):
    error_code: str
