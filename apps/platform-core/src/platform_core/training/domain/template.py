from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from uuid import UUID, uuid4

from platform_core.training.domain.errors import (
    DraftNotReviewedError,
    TemplateArchivedError,
    TemplateDraftNotFoundError,
)


class TemplateStatus(StrEnum):
    DRAFT = "draft"
    PUBLISHED = "published"
    ARCHIVED = "archived"


@dataclass(frozen=True)
class TemplateVersion[ContentT]:
    """A published version. ``published_by`` is empty for the system catalogue."""

    template_id: UUID
    number: int
    content: ContentT
    published_at: datetime
    published_by: UUID | None = None
    id: UUID = field(default_factory=uuid4)


@dataclass
class OrganizationTemplate[ContentT]:
    """The draft is the only part that can be edited. Its publication adds the next version."""

    workspace_id: UUID
    created_by: UUID
    created_at: datetime
    updated_at: datetime
    draft: ContentT | None
    draft_needs_review: bool = False
    latest_version: int = 0
    archived_at: datetime | None = None
    id: UUID = field(default_factory=uuid4)

    @property
    def status(self) -> TemplateStatus:
        if self.archived_at is not None:
            return TemplateStatus.ARCHIVED
        return TemplateStatus.PUBLISHED if self.latest_version else TemplateStatus.DRAFT

    def get_draft(self) -> ContentT:
        if self.draft is None:
            raise TemplateDraftNotFoundError()
        return self.draft

    def save_draft(self, content: ContentT, now: datetime) -> None:
        """A person saves the draft, and this also confirms the check of a generated one."""
        self._check_not_archived()
        self.draft, self.draft_needs_review, self.updated_at = content, False, now

    def publish(self, user_id: UUID, now: datetime) -> TemplateVersion[ContentT]:
        self._check_not_archived()
        content = self.get_draft()
        if self.draft_needs_review:
            raise DraftNotReviewedError()
        version = TemplateVersion(self.id, self.latest_version + 1, content, published_at=now, published_by=user_id)
        self.draft, self.latest_version, self.updated_at = None, version.number, now
        return version

    def archive(self, now: datetime) -> bool:
        """Return False when the template is already in the archive."""
        if self.archived_at is not None:
            return False
        self.archived_at = self.updated_at = now
        return True

    def _check_not_archived(self) -> None:
        if self.archived_at is not None:
            raise TemplateArchivedError()
