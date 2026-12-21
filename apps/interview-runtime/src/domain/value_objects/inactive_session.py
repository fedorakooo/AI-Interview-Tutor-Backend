from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True)
class InactiveSession:
    session_id: UUID
    epoch: int
    # The last attempt to reply to the candidate failed, and none has succeeded after it.
    is_waiting_for_reply: bool
