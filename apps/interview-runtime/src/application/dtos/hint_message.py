from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True)
class HintMessage:
    turn_id: UUID
    event_id: UUID
    seq: int
    text: str
