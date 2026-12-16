from dataclasses import dataclass
from uuid import UUID

from src.domain.value_objects.organization_role import OrganizationRole


@dataclass
class OrganizationMember:
    organization_id: UUID
    user_id: UUID
    role: OrganizationRole
    status: str = "active"
