from dataclasses import dataclass
from uuid import UUID

from src.domain.events.session_event_base import SessionEventBase


@dataclass(frozen=True, kw_only=True)
class HintGiven(SessionEventBase):
    turn_id: UUID
    # The answer to this question is the one that the hint helped with.
    question_seq: int
    text: str
