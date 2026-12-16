from datetime import datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter
from pydantic import BaseModel

from platform_core.identity.public import CurrentUser
from platform_core.workspaces.entities import WorkspaceRole
from platform_core.workspaces.members.use_cases import ChangeMemberRole, ListMembers, RemoveMember, TransferOwnership
from platform_core.workspaces.schemas import ACCESS_RESPONSES, AssignableRole, WorkspaceResponse

OWNER_RESPONSES: dict[int | str, dict[str, Any]] = {
    **ACCESS_RESPONSES,
    409: {"description": "The member is the owner, so the ownership must be transferred first"},
}


class MemberResponse(BaseModel):
    user_id: UUID
    first_name: str
    second_name: str
    email: str
    role: WorkspaceRole
    joined_at: datetime


class MemberRoleResponse(BaseModel):
    user_id: UUID
    role: WorkspaceRole


class MemberRoleRequest(BaseModel):
    role: AssignableRole


class OwnershipTransferRequest(BaseModel):
    user_id: UUID


def create_members_router(
    list_members: ListMembers, change_role: ChangeMemberRole, remove_member: RemoveMember, transfer: TransferOwnership
) -> APIRouter:
    router = APIRouter(prefix="/workspaces/{workspace_id}", tags=["Workspace members"])

    @router.get("/members", responses=ACCESS_RESPONSES)
    async def get_members(workspace_id: UUID, user: CurrentUser) -> list[MemberResponse]:
        return [
            MemberResponse(
                user_id=item.member.user_id,
                first_name=item.account.first_name,
                second_name=item.account.second_name,
                email=item.account.email,
                role=item.member.role,
                joined_at=item.member.joined_at,
            )
            for item in await list_members(workspace_id, user.user_id)
        ]

    @router.patch("/members/{user_id}", responses=OWNER_RESPONSES)
    async def change_member_role(
        workspace_id: UUID, user_id: UUID, user: CurrentUser, body: MemberRoleRequest
    ) -> MemberRoleResponse:
        member = await change_role(workspace_id, user.user_id, user_id, body.role)
        return MemberRoleResponse(user_id=member.user_id, role=member.role)

    @router.delete("/members/{user_id}", status_code=204, responses=OWNER_RESPONSES)
    async def remove(workspace_id: UUID, user_id: UUID, user: CurrentUser) -> None:
        await remove_member(workspace_id, user.user_id, user_id)

    @router.post("/transfer-ownership", responses=ACCESS_RESPONSES)
    async def transfer_ownership(
        workspace_id: UUID, user: CurrentUser, body: OwnershipTransferRequest
    ) -> WorkspaceResponse:
        """Make an active member the owner. The former owner becomes an admin."""
        return WorkspaceResponse.from_access(await transfer(workspace_id, user.user_id, body.user_id))

    return router
