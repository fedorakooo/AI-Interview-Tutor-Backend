from typing import Annotated

from fastapi import APIRouter, Form
from pydantic import BaseModel, SecretStr

from platform_core.identity.access import CurrentUser
from platform_core.identity.passwords.use_cases import ChangePassword, RequestPasswordReset, ResetPassword
from platform_core.identity.policies import NewPassword


class ResetPasswordRequest(BaseModel):
    new_password: NewPassword


class ChangePasswordRequest(ResetPasswordRequest):
    current_password: SecretStr


def create_passwords_router(
    request_reset: RequestPasswordReset, reset_password: ResetPassword, change_user_password: ChangePassword
) -> APIRouter:
    router = APIRouter(prefix="/auth", tags=["Auth"])

    @router.post("/reset-password", responses={500: {"description": "Unexpected server error"}})
    async def request_reset_password(email: Annotated[str, Form()]) -> dict[str, str]:
        await request_reset(email)
        return {"detail": "If the account exists, a reset email has been sent"}

    @router.post(
        "/reset-password/{token}",
        responses={
            404: {"description": "Invalid or expired reset token"},
            500: {"description": "Unexpected server error"},
        },
    )
    async def confirm_reset_password(token: str, reset_password_request: ResetPasswordRequest) -> dict[str, str]:
        await reset_password(token, reset_password_request.new_password.get_secret_value())
        return {"detail": "Password updated successfully"}

    @router.post("/change-password")
    async def change_password(body: ChangePasswordRequest, user: CurrentUser) -> dict[str, str]:
        await change_user_password(
            user.user_id,
            user.auth_version,
            body.current_password.get_secret_value(),
            body.new_password.get_secret_value(),
        )
        return {"detail": "Password updated successfully. Please sign in again"}

    return router
