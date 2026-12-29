from typing import Annotated

from fastapi import APIRouter, Form
from jwt_handler.models import TokenResponse
from pydantic import SecretStr

from platform_core.identity.sessions.use_cases import LogIn, LogOut, RefreshSession


def create_sessions_router(log_in: LogIn, refresh_session: RefreshSession, log_out: LogOut) -> APIRouter:
    router = APIRouter(prefix="/auth", tags=["Auth"])

    @router.post(
        "/token",
        response_model=TokenResponse,
        responses={
            401: {"description": "Invalid password or login"},
            403: {"description": "User is blocked"},
            500: {"description": "Unexpected server error"},
        },
    )
    async def token(
        username: Annotated[str, Form()],
        password: Annotated[SecretStr, Form()],
        totp_code: Annotated[str | None, Form()] = None,
        recovery_code: Annotated[SecretStr | None, Form()] = None,
    ) -> TokenResponse:
        recovery = recovery_code.get_secret_value() if recovery_code is not None else None
        return TokenResponse.from_dto(await log_in(username, password.get_secret_value(), totp_code, recovery))

    @router.post(
        "/refresh",
        response_model=TokenResponse,
        responses={
            401: {"description": "Invalid or expired refresh token"},
            403: {"description": "User is blocked"},
            500: {"description": "Unexpected server error"},
        },
    )
    async def auth_refresh(refresh_token: Annotated[str, Form()]) -> TokenResponse:
        return TokenResponse.from_dto(await refresh_session(refresh_token))

    @router.post("/logout", responses={401: {"description": "Invalid refresh token"}})
    async def logout(refresh_token: Annotated[str, Form()]) -> dict[str, str]:
        await log_out(refresh_token)
        return {"detail": "Logged out successfully"}

    return router
