"""What the other modules may use from Learning."""

from uuid import UUID

from platform_core.learning.entities import SourceFormat
from platform_core.learning.repository import PreferenceRepository
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork

__all__ = ["SourceFormat", "get_preferred_format"]


async def get_preferred_format(user_id: UUID, uow: SqlAlchemyUnitOfWork) -> SourceFormat | None:
    """Return the format of the sources that the person prefers."""
    return await PreferenceRepository(uow.session).get(user_id)
