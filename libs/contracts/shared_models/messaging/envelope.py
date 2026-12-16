from datetime import UTC, datetime
from uuid import UUID, uuid4

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field


class EventEnvelope[PayloadT](BaseModel):
    """Common wrapper of every event in the ``platform.events`` exchange.

    The payload carries identifiers and codes, not transcripts, scores or email addresses.
    """

    model_config = ConfigDict(frozen=True)

    event_id: UUID = Field(default_factory=uuid4, description="Consumers use it to skip a repeated delivery.")
    event_type: str = Field(
        max_length=96,
        pattern=r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$",
        description="Routing key of the event, for example interview.completed.",
    )
    schema_version: int = Field(default=1, ge=1, description="Version of the payload.")
    occurred_at: AwareDatetime = Field(default_factory=lambda: datetime.now(UTC))
    correlation_id: UUID = Field(default_factory=uuid4, description="Links the messages of one business operation.")
    workspace_id: UUID | None = None
    payload: PayloadT
