from typing import Any
from uuid import UUID

from fastapi import APIRouter
from pydantic import BaseModel, Field

from platform_core.identity.public import CurrentUser
from platform_core.workspaces.organizations.use_cases import (
    CloseOrganization,
    CreateOrganization,
    GetWorkspace,
    ListWorkspaces,
    UpdateWorkspace,
    WorkspaceChanges,
)
from platform_core.workspaces.schemas import ACCESS_RESPONSES, WorkspaceName, WorkspaceResponse

CONFLICT: dict[int | str, dict[str, Any]] = {409: {"description": "Only organizations have this setting"}}


class OrganizationCreateRequest(BaseModel):
    name: WorkspaceName


class WorkspaceUpdateRequest(BaseModel):
    name: WorkspaceName | None = None
    retention_days: int | None = Field(default=None, ge=30, le=3650)
    personal_features_enabled: bool | None = None


def create_organizations_router(
    list_workspaces: ListWorkspaces,
    create_organization: CreateOrganization,
    get_workspace: GetWorkspace,
    update_workspace: UpdateWorkspace,
    close_organization: CloseOrganization,
) -> APIRouter:
    router = APIRouter(prefix="/workspaces", tags=["Workspaces"])

    @router.get("")
    async def get_my_workspaces(user: CurrentUser) -> list[WorkspaceResponse]:
        return [WorkspaceResponse.from_access(item) for item in await list_workspaces(user.user_id)]

    @router.post(
        "",
        status_code=201,
        responses={409: {"description": "The installation is for one organization and has it already"}},
    )
    async def create(user: CurrentUser, body: OrganizationCreateRequest) -> WorkspaceResponse:
        """Create an organization. The personal workspace is created at the registration."""
        return WorkspaceResponse.from_access(await create_organization(user.user_id, body.name))

    @router.get("/{workspace_id}", responses=ACCESS_RESPONSES)
    async def get_one(workspace_id: UUID, user: CurrentUser) -> WorkspaceResponse:
        return WorkspaceResponse.from_access(await get_workspace(workspace_id, user.user_id))

    @router.patch("/{workspace_id}", responses={**ACCESS_RESPONSES, **CONFLICT})
    async def update(workspace_id: UUID, user: CurrentUser, body: WorkspaceUpdateRequest) -> WorkspaceResponse:
        changes = WorkspaceChanges(body.name, body.retention_days, body.personal_features_enabled)
        return WorkspaceResponse.from_access(await update_workspace(workspace_id, user.user_id, changes))

    @router.delete("/{workspace_id}", status_code=204, responses=ACCESS_RESPONSES)
    async def close(workspace_id: UUID, user: CurrentUser) -> None:
        """Close an organization at once for everybody."""
        await close_organization(workspace_id, user.user_id)

    return router
