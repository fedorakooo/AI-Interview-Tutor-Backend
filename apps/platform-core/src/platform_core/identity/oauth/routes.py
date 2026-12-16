from fastapi import APIRouter
from jwt_handler.models import TokenResponse
from pydantic import BaseModel

from platform_core.identity.oauth.use_cases import CompleteOAuth, StartOAuth


class OAuthCallbackBody(BaseModel):
    code: str
    state: str
    totp_code: str | None = None


def create_oauth_router(start: StartOAuth, complete: CompleteOAuth) -> APIRouter:
    router = APIRouter(prefix="/auth/oauth", tags=["OAuth"])

    @router.get("/{provider}")
    @router.post("/{provider}")
    async def oauth_start(provider: str) -> dict[str, str]:
        result = await start(provider)
        return {"authorization_url": result.authorization_url, "state": result.state}

    @router.get("/{provider}/start")
    @router.post("/{provider}/start")
    async def oauth_start_explicit(provider: str) -> dict[str, str]:
        return await oauth_start(provider)

    @router.get("/{provider}/callback", response_model=TokenResponse)
    async def oauth_callback_get(provider: str, code: str, state: str, totp_code: str | None = None) -> TokenResponse:
        return TokenResponse.from_dto(await complete(provider, code, state, totp_code))

    @router.post("/{provider}/callback", response_model=TokenResponse)
    async def oauth_callback_post(provider: str, body: OAuthCallbackBody) -> TokenResponse:
        return TokenResponse.from_dto(await complete(provider, body.code, body.state, body.totp_code))

    return router
