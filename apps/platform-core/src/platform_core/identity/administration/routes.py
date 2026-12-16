from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field, field_validator
from shared_models.billing.entitlements import SubscriptionTier

from platform_core.identity.access import PlatformAdmin
from platform_core.identity.administration.use_cases import FindUsers, GetUser, SetSubscriptionTier, UpdateUser
from platform_core.identity.entities import OrderField, UserFilter, UserSortField
from platform_core.identity.schemas import UserResponse, UserUpdateRequest

RESPONSES: dict[int | str, dict[str, Any]] = {
    401: {"description": "Not authenticated"},
    403: {"description": "Insufficient permissions or user is blocked"},
    500: {"description": "Unexpected server error"},
}


class AdminUserUpdateRequest(UserUpdateRequest):
    """Admin update payload; may block or unblock a user."""

    is_blocked: bool | None = None


class UsersResponse(BaseModel):
    users: list[UserResponse]
    total: int


class UserFilterRequest(BaseModel):
    page: int = Field(default=1, ge=1)
    limit: int = Field(default=30, ge=1, le=100)
    filter_by_name: str | None = Field(default=None, max_length=100)
    sort_by: UserSortField = UserSortField.SECOND_NAME
    order_by: OrderField = OrderField.ASC

    @field_validator("filter_by_name")
    @classmethod
    def validate_name_filter(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("Name filter cannot be empty string")
        return value

    def to_filter(self) -> UserFilter:
        return UserFilter(self.page, self.limit, self.sort_by, self.order_by, self.filter_by_name)


def create_administration_router(
    get_user: GetUser, find_users: FindUsers, update: UpdateUser, set_tier: SetSubscriptionTier
) -> APIRouter:
    router = APIRouter()

    @router.get(
        "/user/{user_id}",
        tags=["User Management"],
        response_model=UserResponse,
        responses={**RESPONSES, 404: {"description": "User not found"}},
    )
    async def get_user_by_id(user_id: UUID, _: PlatformAdmin) -> UserResponse:
        return UserResponse.from_user(await get_user(user_id))

    @router.get("/users", tags=["User Management"], response_model=UsersResponse, responses=RESPONSES)
    async def get_users(_: PlatformAdmin, user_filter_request: Annotated[UserFilterRequest, Query()]) -> UsersResponse:
        users, total = await find_users(user_filter_request.to_filter())
        return UsersResponse(users=[UserResponse.from_user(user) for user in users], total=total)

    @router.patch("/user/{user_id}", tags=["User Management"], response_model=UserResponse, responses=RESPONSES)
    async def update_user(
        user_id: UUID, admin: PlatformAdmin, user_update_request: AdminUserUpdateRequest
    ) -> UserResponse:
        user = await update(
            user_id, user_update_request.to_changes(), user_update_request.is_blocked, actor_user_id=admin.user_id
        )
        return UserResponse.from_user(user)

    @router.post("/billing/admin/set-tier/{user_id}", tags=["Billing"])
    async def admin_set_tier(user_id: UUID, tier: SubscriptionTier, admin: PlatformAdmin) -> dict[str, str]:
        await set_tier(user_id, tier.value, actor_user_id=admin.user_id)
        return {"detail": f"Tier set to {tier.value}"}

    return router
