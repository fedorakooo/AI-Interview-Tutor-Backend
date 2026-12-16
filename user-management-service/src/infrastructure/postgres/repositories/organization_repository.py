from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.domain.entities.organization import OrganizationMember
from src.domain.interfaces.database.repositories.organization_repository import IOrganizationRepository
from src.infrastructure.postgres.schemas.organization import OrganizationMemberORM


class OrganizationPostgresRepository(IOrganizationRepository):
    def __init__(self, session: AsyncSession):
        self._session = session

    async def get_member(self, organization_id: UUID, user_id: UUID) -> OrganizationMember | None:
        result = await self._session.execute(
            select(OrganizationMemberORM).where(
                OrganizationMemberORM.organization_id == organization_id,
                OrganizationMemberORM.user_id == user_id,
            )
        )
        orm = result.scalar_one_or_none()
        return orm.to_entity() if orm else None
