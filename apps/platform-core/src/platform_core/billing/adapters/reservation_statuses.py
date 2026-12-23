from collections.abc import Collection
from uuid import UUID

from platform_core.billing.adapters.usage_repository import ReservationRepository
from platform_core.billing.domain.reservation import ReservationStatus
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork


async def get_reservation_statuses(
    operation_ids: Collection[UUID], uow: SqlAlchemyUnitOfWork
) -> dict[UUID, ReservationStatus]:
    """Tell which operations are charged, held or given back. An unknown operation is left out."""
    return await ReservationRepository(uow.session).get_statuses(operation_ids)
