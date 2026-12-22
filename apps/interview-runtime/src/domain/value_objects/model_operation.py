from dataclasses import dataclass
from typing import Self
from uuid import UUID


@dataclass(frozen=True)
class ModelOperation:
    """Names what a model call belongs to. The id goes with the call, so its cost is never lost with the result."""

    session_id: UUID
    workspace_id: UUID | None
    step_id: UUID

    @property
    def id(self) -> str:
        # Core counts only its own sessions.
        if self.workspace_id is None:
            return str(self.step_id)
        return f"{self.workspace_id}/{self.session_id}/{self.step_id}"

    @classmethod
    def parse(cls, operation_id: str) -> Self | None:
        """Return None for a call that belongs to no session of Core."""
        parts = operation_id.split("/")
        if len(parts) != 3:
            return None
        workspace_id, session_id, step_id = map(UUID, parts)
        return cls(session_id=session_id, workspace_id=workspace_id, step_id=step_id)
