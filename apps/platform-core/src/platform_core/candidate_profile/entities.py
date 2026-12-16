from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum, auto
from typing import Any
from uuid import UUID, uuid4


class CvStatus(StrEnum):
    PENDING = auto()
    COMPLETED = auto()
    FAILED = auto()


@dataclass(frozen=True)
class CvFile:
    """A file as the user sent it."""

    content: bytes = field(repr=False)
    content_type: str | None
    filename: str | None = field(default=None, repr=False)


@dataclass(kw_only=True)
class CvDocument:
    """A CV of one user in one workspace. Nobody else sees it, not even the owner of the organization."""

    id: UUID = field(default_factory=uuid4)
    workspace_id: UUID
    user_id: UUID
    correlation_id: UUID = field(default_factory=uuid4)
    object_key: str
    original_filename: str | None = field(default=None, repr=False)
    status: CvStatus = CvStatus.PENDING
    error_code: str | None = None
    data: dict[str, Any] | None = field(default=None, repr=False)
    schema_version: int | None = None
    analysis_requested_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    analysis_repeats: int = 0
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def complete(self, data: dict[str, Any], schema_version: int) -> bool:
        """The first result stays. It also replaces a failure, for example when it comes after the timeout."""
        if self.status == CvStatus.COMPLETED:
            return False
        self.status, self.error_code = CvStatus.COMPLETED, None
        self.data, self.schema_version = data, schema_version
        return True

    def fail(self, error_code: str) -> bool:
        if self.status != CvStatus.PENDING:
            return False
        self.status, self.error_code = CvStatus.FAILED, error_code
        return True
