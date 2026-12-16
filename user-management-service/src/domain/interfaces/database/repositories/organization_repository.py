from abc import ABC, abstractmethod
from uuid import UUID

from src.domain.entities.organization import OrganizationMember


class IOrganizationRepository(ABC):
    """Reads the copy of the workspaces. Platform Core writes it, so nothing here may change it."""

    @abstractmethod
    async def get_member(self, organization_id: UUID, user_id: UUID) -> OrganizationMember | None:
        pass
