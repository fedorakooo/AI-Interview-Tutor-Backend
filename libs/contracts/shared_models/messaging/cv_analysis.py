from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class CVAnalysisJobMessage(BaseModel):
    """Inbound RabbitMQ job published when a CV upload is accepted."""

    model_config = ConfigDict(str_strip_whitespace=True)

    correlation_id: UUID = Field(description="Idempotency key for a single CV upload attempt.")
    user_id: UUID
    s3_object_key: str = Field(min_length=1, max_length=512, description="S3 object key for the uploaded PDF.")
    original_filename: str | None = Field(default=None, max_length=255)
    published_at: datetime

    @model_validator(mode="before")
    @classmethod
    def _accept_legacy_payload(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data

        payload = dict(data)

        if "s3_object_key" not in payload and "url" in payload:
            payload["s3_object_key"] = payload.pop("url")

        if "correlation_id" not in payload:
            payload["correlation_id"] = str(uuid4())

        payload.pop("subject", None)
        payload.pop("body", None)
        return payload

    @field_validator("published_at", mode="before")
    @classmethod
    def _parse_published_at(cls, value: datetime | str) -> datetime:
        if isinstance(value, datetime):
            return value if value.tzinfo else value.replace(tzinfo=UTC)
        return datetime.fromisoformat(value)
