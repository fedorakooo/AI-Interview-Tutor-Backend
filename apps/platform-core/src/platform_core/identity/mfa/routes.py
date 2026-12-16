from fastapi import APIRouter
from pydantic import BaseModel, Field

from platform_core.identity.access import PlatformAdmin
from platform_core.identity.mfa.use_cases import SetUpMfa, VerifyMfa


class MFASetupResponse(BaseModel):
    secret: str
    otpauth_uri: str


class MFAVerifyRequest(BaseModel):
    code: str = Field(min_length=6, max_length=8)


def create_mfa_router(set_up_mfa: SetUpMfa, verify_mfa: VerifyMfa) -> APIRouter:
    router = APIRouter(prefix="/auth/mfa", tags=["MFA"])

    @router.post("/setup", response_model=MFASetupResponse)
    async def mfa_setup(admin: PlatformAdmin) -> MFASetupResponse:
        setup = await set_up_mfa(admin.user_id)
        return MFASetupResponse(secret=setup.secret, otpauth_uri=setup.otpauth_uri)

    @router.post("/verify")
    async def mfa_verify(body: MFAVerifyRequest, admin: PlatformAdmin) -> dict[str, bool]:
        await verify_mfa(admin.user_id, body.code)
        return {"verified": True}

    return router
