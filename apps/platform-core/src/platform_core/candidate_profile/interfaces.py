from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Collection
from datetime import datetime
from typing import Any
from uuid import UUID

from platform_core.candidate_profile.entities import CvDocument


class ICvRepository(ABC):
    """Every read for a user needs the workspace and the user together, so a CV never leaks between workspaces."""

    @abstractmethod
    async def add(self, cv: CvDocument) -> None: ...

    @abstractmethod
    async def save(self, cv: CvDocument) -> None: ...

    @abstractmethod
    async def get(self, workspace_id: UUID, user_id: UUID, cv_id: UUID) -> CvDocument | None: ...

    @abstractmethod
    async def find(self, workspace_id: UUID, user_id: UUID) -> list[CvDocument]:
        """Return the newest first."""

    @abstractmethod
    async def count(self, workspace_id: UUID, user_id: UUID) -> int: ...

    @abstractmethod
    async def get_by_correlation_id(self, correlation_id: UUID, *, for_update: bool = False) -> CvDocument | None:
        """Only for the results of the worker and for the other services."""

    @abstractmethod
    async def take_overdue(self, requested_before: datetime, limit: int) -> list[CvDocument]:
        """Lock the CVs whose result has not come and skip those that another process has locked."""

    @abstractmethod
    async def find_stored_keys(self, keys: Collection[str]) -> set[str]: ...

    @abstractmethod
    async def delete(self, *, user_id: UUID, workspace_id: UUID | None = None, cv_id: UUID | None = None) -> int:
        """Delete the matching CVs with their data and remember their files for the deletion from the storage."""

    @abstractmethod
    async def delete_from_workspace(self, workspace_id: UUID, created_before: datetime | None = None) -> int:
        """Like ``delete``, but for the CVs of all people in the workspace."""


class ICvFileDeletionRepository(ABC):
    @abstractmethod
    async def add(self, object_key: str) -> None: ...

    @abstractmethod
    async def take(self, limit: int) -> list[str]:
        """Lock the files whose turn has come and skip those that another process has locked."""

    @abstractmethod
    async def finish(self, object_key: str) -> None: ...

    @abstractmethod
    async def postpone(self, object_key: str) -> None: ...

    @abstractmethod
    async def has_any(self, prefix: str) -> bool: ...


class ILegacyCvResultRepository(ABC):
    """TEMP(step-5.12): the results of the hiring flow. A CV that user-management-service does not know is ignored."""

    @abstractmethod
    async def complete(self, correlation_id: UUID, data: dict[str, Any], schema_version: int) -> None: ...

    @abstractmethod
    async def fail(self, correlation_id: UUID, error_code: str) -> None: ...

    @abstractmethod
    async def get_data(self, correlation_id: UUID) -> dict[str, Any] | None: ...

    @abstractmethod
    async def erase(self, correlation_id: UUID) -> None: ...


class ICvStorage(ABC):
    """Every method raises ``CvStorageError`` when the storage does not do what it is asked for."""

    @abstractmethod
    async def put(self, key: str, content: bytes, content_type: str = "application/pdf") -> None: ...

    @abstractmethod
    async def get(self, key: str) -> bytes | None:
        """Return None when there is no such file."""

    @abstractmethod
    async def delete(self, key: str) -> None:
        """A file that does not exist is not an error."""

    @abstractmethod
    def find_old(self, prefix: str, stored_before: datetime) -> AsyncIterator[list[str]]:
        """Return the keys page by page."""
