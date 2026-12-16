from datetime import datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter
from pydantic import BaseModel, EmailStr

from platform_core.identity.public import CurrentUser
from platform_core.workspaces.entities import Invitation, WorkspaceRole
from platform_core.workspaces.invitations.use_cases import (
    AcceptInvitation,
    CreateInvitation,
    ListInvitations,
    RevokeInvitation,
)
from platform_core.workspaces.schemas import ACCESS_RESPONSES, AssignableRole, WorkspaceResponse

INVITATION_CONFLICT: dict[int | str, dict[str, Any]] = {
    409: {"description": "The invitation is used or revoked, or the address is already invited or a member"}
}
CREATION_CONFLICT: dict[int | str, dict[str, Any]] = {
    409: {
        "description": "The address is already invited or a member, there is no active plan (PLAN_REQUIRED),"
        " or every seat is taken (SEAT_LIMIT_REACHED)"
    }
}


class InvitationCreateRequest(BaseModel):
    email: EmailStr
    role: AssignableRole = WorkspaceRole.MEMBER


class InvitationResponse(BaseModel):
    id: UUID
    email: str
    role: WorkspaceRole
    created_at: datetime
    expires_at: datetime

    @classmethod
    def from_invitation(cls, invitation: Invitation) -> "InvitationResponse":
        return cls(
            id=invitation.id,
            email=invitation.email,
            role=invitation.role,
            created_at=invitation.created_at,
            expires_at=invitation.expires_at,
        )


class CreatedInvitationResponse(InvitationResponse):
    # TEMP(step-3.4): nobody sends the invitation yet, so the inviter passes the token on. The email replaces it.
    invitation_token: str


def create_invitations_router(
    create_invitation: CreateInvitation,
    list_invitations: ListInvitations,
    revoke_invitation: RevokeInvitation,
    accept_invitation: AcceptInvitation,
) -> APIRouter:
    router = APIRouter(tags=["Workspace invitations"])

    @router.post(
        "/workspaces/{workspace_id}/invitations", status_code=201, responses={**ACCESS_RESPONSES, **CREATION_CONFLICT}
    )
    async def create(workspace_id: UUID, user: CurrentUser, body: InvitationCreateRequest) -> CreatedInvitationResponse:
        """Invite an address for 7 days. The token is shown only in this answer."""
        created = await create_invitation(workspace_id, user.user_id, body.email, body.role)
        shown = InvitationResponse.from_invitation(created.invitation)
        return CreatedInvitationResponse(**shown.model_dump(), invitation_token=created.token.get_secret_value())

    @router.get("/workspaces/{workspace_id}/invitations", responses=ACCESS_RESPONSES)
    async def get_invitations(workspace_id: UUID, user: CurrentUser) -> list[InvitationResponse]:
        """Return the invitations that can still be accepted."""
        return [InvitationResponse.from_invitation(item) for item in await list_invitations(workspace_id, user.user_id)]

    @router.delete(
        "/workspaces/{workspace_id}/invitations/{invitation_id}",
        status_code=204,
        responses={**ACCESS_RESPONSES, **INVITATION_CONFLICT},
    )
    async def revoke(workspace_id: UUID, invitation_id: UUID, user: CurrentUser) -> None:
        await revoke_invitation(workspace_id, user.user_id, invitation_id)

    @router.post(
        "/workspace-invitations/{token}/accept",
        responses={
            403: {"description": "The invitation is for another address, or the address is not verified"},
            404: {"description": "Invitation not found"},
            410: {"description": "The invitation has expired"},
            **INVITATION_CONFLICT,
        },
    )
    async def accept(token: str, user: CurrentUser) -> WorkspaceResponse:
        return WorkspaceResponse.from_access(await accept_invitation(token, user.user_id))

    return router
