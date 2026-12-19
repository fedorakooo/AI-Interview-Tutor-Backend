from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class OutboxMessage:
    id: int
    event_type: str
    body: Mapping[str, Any] = field(repr=False)
