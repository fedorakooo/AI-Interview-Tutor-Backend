from collections.abc import Callable, Iterable
from typing import Self
from uuid import UUID

from fastapi import APIRouter
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from platform_core.identity.public import CurrentUser
from platform_core.notifications.models import NotificationPreferenceORM
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork


class NotificationPreferences(BaseModel):
    """Security emails and the results of a direct action, such as an invitation, do not depend on these values."""

    email_product: bool = True
    email_marketing: bool = False
    email_interview_complete: bool = True
    email_plan_ready: bool = True
    email_weekly_digest: bool = True
    in_app: bool = True
    quiet_hours_start: int | None = Field(default=None, ge=0, le=23)
    quiet_hours_end: int | None = Field(default=None, ge=0, le=23)

    @model_validator(mode="after")
    def _check_quiet_hours(self) -> Self:
        if self.quiet_hours_start is not None and self.quiet_hours_start == self.quiet_hours_end:
            raise ValueError("Quiet hours must start and end at different hours")
        return self


async def get_preferences(user_ids: Iterable[UUID], session: AsyncSession) -> dict[UUID, NotificationPreferences]:
    ids = list(user_ids)
    rows = await session.scalars(select(NotificationPreferenceORM).where(NotificationPreferenceORM.user_id.in_(ids)))
    stored = {row.user_id: NotificationPreferences.model_validate(row, from_attributes=True) for row in rows}
    return {user_id: stored.get(user_id, NotificationPreferences()) for user_id in ids}


def create_preferences_router(unit_of_work: Callable[[], SqlAlchemyUnitOfWork]) -> APIRouter:
    router = APIRouter(prefix="/user/me/notification-preferences", tags=["Notifications"])

    @router.get("")
    async def get_my_preferences(user: CurrentUser) -> NotificationPreferences:
        async with unit_of_work() as uow:
            return (await get_preferences([user.user_id], uow.session))[user.user_id]

    @router.put("")
    async def replace_my_preferences(user: CurrentUser, body: NotificationPreferences) -> NotificationPreferences:
        values = body.model_dump()
        async with unit_of_work() as uow:
            await uow.session.execute(
                insert(NotificationPreferenceORM)
                .values(user_id=user.user_id, **values)
                .on_conflict_do_update(index_elements=["user_id"], set_={**values, "updated_at": func.now()})
            )
        return body

    return router
