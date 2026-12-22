from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID, uuid4


@dataclass(frozen=True, kw_only=True)
class InterviewDraft[ContentT]:
    """What a person can start one interview from. It belongs to this person in this workspace.

    ``content`` comes from a model that read a pasted text. The text itself is never stored.
    """

    workspace_id: UUID
    user_id: UUID
    content: ContentT = field(repr=False)
    created_at: datetime
    expires_at: datetime
    id: UUID = field(default_factory=uuid4)
