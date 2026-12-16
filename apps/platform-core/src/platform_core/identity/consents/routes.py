from datetime import datetime

from fastapi import APIRouter
from pydantic import BaseModel, Field

from platform_core.identity.access import CurrentUser
from platform_core.identity.consents.documents import CURRENT_VERSIONS
from platform_core.identity.consents.use_cases import AcceptConsent, GetConsents
from platform_core.identity.entities import ConsentKind


class ConsentRequest(BaseModel):
    kind: ConsentKind
    document_version: str = Field(min_length=1, max_length=32, description="The version that the user has read")


class ConsentResponse(BaseModel):
    kind: ConsentKind
    document_version: str = Field(description="The current version of the document")
    accepted_at: datetime | None = Field(description="Empty until the user accepts the current version")


def create_consents_router(get_consents: GetConsents, accept_consent: AcceptConsent) -> APIRouter:
    router = APIRouter(prefix="/user/me/consents", tags=["Consents"])

    @router.get("")
    async def get_my_consents(user: CurrentUser) -> list[ConsentResponse]:
        return [
            ConsentResponse(
                kind=kind, document_version=CURRENT_VERSIONS[kind], accepted_at=consent.accepted_at if consent else None
            )
            for kind, consent in (await get_consents(user.user_id)).items()
        ]

    @router.post(
        "",
        status_code=201,
        responses={409: {"description": "Another version of the document is current (CONSENT_VERSION_OUTDATED)"}},
    )
    async def accept(user: CurrentUser, body: ConsentRequest) -> ConsentResponse:
        consent = await accept_consent(user.user_id, body.kind, body.document_version)
        return ConsentResponse(
            kind=consent.kind, document_version=consent.document_version, accepted_at=consent.accepted_at
        )

    return router
