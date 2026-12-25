from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4


@dataclass(frozen=True, kw_only=True)
class InterviewDraft[ContentT]:
    """What a person can start one interview from. It belongs to this person in this workspace.

    ``content`` comes from a model that read a pasted text. The text itself is never stored. ``topic_reasons`` tells by
    the id of a topic why another module chose it. Training stores it and never looks inside.
    """

    workspace_id: UUID
    user_id: UUID
    content: ContentT = field(repr=False)
    created_at: datetime
    expires_at: datetime
    topic_reasons: Mapping[str, Mapping[str, Any]] | None = field(default=None, repr=False)
    id: UUID = field(default_factory=uuid4)
