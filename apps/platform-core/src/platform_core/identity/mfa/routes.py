from typing import Annotated

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field

from platform_core.identity.access import PlatformAdmin
from platform_core.identity.mfa.use_cases import RotateRecoveryCodes, SetUpMfa, VerifyMfa
from platform_core.platform.http.auth import oauth2_scheme

AccessToken = Annotated[str, Depends(oauth2_scheme)]


class MFASetupResponse(BaseModel):
    secret: str
    otpauth_uri: str


class MFAVerifyRequest(BaseModel):
    code: str = Field(min_length=6, max_length=8)


class MFAVerifyResponse(BaseModel):
    verified: bool
    recovery_codes: list[str] | None = None


class RecoveryCodesResponse(BaseModel):
    recovery_codes: list[str]


def create_mfa_router(set_up_mfa: SetUpMfa, verify_mfa: VerifyMfa, rotate: RotateRecoveryCodes) -> APIRouter:
    router = APIRouter(prefix="/auth/mfa", tags=["MFA"])

    @router.post("/setup", response_model=MFASetupResponse)
    async def mfa_setup(admin: PlatformAdmin, response: Response) -> MFASetupResponse:
        response.headers["Cache-Control"] = "no-store"
        setup = await set_up_mfa(admin.user_id, admin.auth_version)
        return MFASetupResponse(secret=setup.secret, otpauth_uri=setup.otpauth_uri)

    @router.post("/verify", response_model_exclude_none=True)
    async def mfa_verify(body: MFAVerifyRequest, admin: PlatformAdmin, response: Response) -> MFAVerifyResponse:
        """Return the one-time recovery codes only on first activation."""
        response.headers["Cache-Control"] = "no-store"
        codes = await verify_mfa(admin.user_id, admin.auth_version, body.code)
        return MFAVerifyResponse(verified=True, recovery_codes=codes)

    @router.post("/replacement/setup")
    async def start_replacement(admin: PlatformAdmin, token: AccessToken, response: Response) -> MFASetupResponse:
        """Start replacement in the same session that redeemed a recovery code."""
        response.headers["Cache-Control"] = "no-store"
        setup = await set_up_mfa(admin.user_id, admin.auth_version, replacement_token=token)
        return MFASetupResponse(secret=setup.secret, otpauth_uri=setup.otpauth_uri)

    @router.post("/replacement/verify")
    async def confirm_replacement(
        body: MFAVerifyRequest, admin: PlatformAdmin, token: AccessToken, response: Response
    ) -> MFAVerifyResponse:
        """Replace the authenticator, revoke prior sessions and issue fresh recovery codes."""
        response.headers["Cache-Control"] = "no-store"
        codes = await verify_mfa(admin.user_id, admin.auth_version, body.code, replacement_token=token)
        return MFAVerifyResponse(verified=True, recovery_codes=codes)

    @router.post("/recovery-codes")
    async def replace_recovery_codes(
        body: MFAVerifyRequest, admin: PlatformAdmin, response: Response
    ) -> RecoveryCodesResponse:
        """Confirm the current authenticator code and invalidate all previous recovery codes."""
        response.headers["Cache-Control"] = "no-store"
        return RecoveryCodesResponse(recovery_codes=await rotate(admin.user_id, admin.auth_version, body.code))

    return router
