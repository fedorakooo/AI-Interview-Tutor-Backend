from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.domain.entities.user import User
from src.domain.interfaces.database.repositories.user_repository import IUserRepository
from src.infrastructure.postgres.schemas.user import UserORM


class UserPostgresRepository(IUserRepository):
    def __init__(self, session: AsyncSession):
        self._session = session

    async def get_by_id(self, user_id: UUID) -> User | None:
        user_orm = await self._session.scalar(select(UserORM).where(UserORM.id == user_id))
        return user_orm.to_entity() if user_orm else None

    async def get_by_email(self, email: str) -> User | None:
        user_orm = await self._session.scalar(select(UserORM).where(UserORM.email == email))
        return user_orm.to_entity() if user_orm else None
