from dataclasses import dataclass

from src.domain.events.core_event_base import CoreEventBase


@dataclass(frozen=True, kw_only=True)
class ModelUsageRecorded(CoreEventBase):
    agent: str
    provider: str
    model: str
    # Empty when the provider did not report them.
    input_tokens: int | None = None
    output_tokens: int | None = None
