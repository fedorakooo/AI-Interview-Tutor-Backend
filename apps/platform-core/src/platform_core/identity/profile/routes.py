from typing import Any

from fastapi import APIRouter

from platform_core.identity.access import CurrentUser
from platform_core.identity.profile.deletion import DeleteAccount
from platform_core.identity.profile.use_cases import GetProfile, UpdateProfile
from platform_core.identity.schemas import UserResponse, UserUpdateRequest

RESPONSES: dict[int | str, dict[str, Any]] = {
    403: {"description": "Requesting user is blocked"},
    500: {"description": "Unexpected server error"},
}


def create_profile_router(
    get_profile: GetProfile, update_profile: UpdateProfile, delete_account: DeleteAccount
) -> APIRouter:
    router = APIRouter(prefix="/user/me", tags=["Current User"])

    @router.get("/", response_model=UserResponse, responses=RESPONSES)
    async def get_me(user: CurrentUser) -> UserResponse:
        return UserResponse.from_user(await get_profile(user.user_id))

    @router.patch("/", response_model=UserResponse, responses=RESPONSES)
    async def update_me(user: CurrentUser, user_update_request: UserUpdateRequest) -> UserResponse:
        return UserResponse.from_user(await update_profile(user.user_id, user_update_request.to_changes()))

    @router.delete(
        "/",
        status_code=204,
        responses={**RESPONSES, 409: {"description": "Account is referenced by retained records"}},
    )
    async def delete_me(user: CurrentUser) -> None:
        await delete_account(user.user_id)

    return router
