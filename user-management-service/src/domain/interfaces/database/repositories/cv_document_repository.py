from abc import ABC, abstractmethod
from uuid import UUID

from src.domain.entities.cv_document import CvDocument


class ICvDocumentRepository(ABC):
    @abstractmethod
    async def list_by_user_id(self, user_id: UUID) -> list[CvDocument]:
        """Return the CVs of the user from all workspaces, the newest first."""
