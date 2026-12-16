from fastapi import APIRouter

from platform_core.identity.access import CurrentUser
from platform_core.identity.email_verification.use_cases import RequestEmailVerification, VerifyEmail


def create_email_verification_router(request_verification: RequestEmailVerification, verify: VerifyEmail) -> APIRouter:
    router = APIRouter(prefix="/auth", tags=["Auth"])

    @router.post("/verify-email")
    async def request_verify_email(user: CurrentUser) -> dict[str, str]:
        await request_verification(user.user_id)
        return {"detail": "Verification email sent"}

    @router.post("/verify-email/{token}", responses={404: {"description": "Invalid or expired verification token"}})
    async def confirm_verify_email(token: str) -> dict[str, str]:
        await verify(token)
        return {"detail": "Email verified successfully"}

    return router
