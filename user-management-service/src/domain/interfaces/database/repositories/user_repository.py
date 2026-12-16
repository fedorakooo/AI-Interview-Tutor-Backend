from abc import ABC, abstractmethod
from uuid import UUID

from src.domain.entities.user import User


class IUserRepository(ABC):
    """Reads the accounts. Platform Core owns the table, so nothing here may write to it."""

    @abstractmethod
    async def get_by_id(self, user_id: UUID) -> User | None:
        """Returns one user by ID or None."""
        pass
