"""TEMP(step-5.12): the routes that user-management-service had, with the rules of the new module."""

from uuid import UUID

from fastapi import APIRouter
from pydantic import BaseModel, EmailStr

from platform_core.identity.public import CurrentUser
from platform_core.workspaces.legacy_orgs.copy import LegacyOrganization, LegacyRole
from platform_core.workspaces.legacy_orgs.use_cases import (
    AddLegacyMember,
    ChangeLegacyRole,
    ListLegacyOrganizations,
    RemoveLegacyMember,
)
from platform_core.workspaces.organizations.use_cases import CreateOrganization
from platform_core.workspaces.schemas import WorkspaceName


class OrgCreate(BaseModel):
    name: WorkspaceName


class OrgMemberCreate(BaseModel):
    email: EmailStr
    role: LegacyRole = LegacyRole.RECRUITER


class OrgMemberView(BaseModel):
    user_id: UUID
    role: LegacyRole


class OrgMemberRoleUpdate(BaseModel):
    role: LegacyRole


class OrgView(BaseModel):
    org_id: UUID
    name: str
    owner_user_id: UUID
    plan: str
    retention_days: int


def create_legacy_orgs_router(
    create_organization: CreateOrganization,
    list_organizations: ListLegacyOrganizations,
    add_member: AddLegacyMember,
    change_role: ChangeLegacyRole,
    remove_member: RemoveLegacyMember,
) -> APIRouter:
    router = APIRouter(prefix="/orgs", tags=["Organizations"], deprecated=True)

    @router.post("", status_code=201)
    async def create_org(body: OrgCreate, user: CurrentUser) -> OrgView:
        created = (await create_organization(user.user_id, body.name)).workspace
        [found] = [item for item in await list_organizations(user.user_id) if item.id == created.id]
        return _to_view(found)

    @router.get("/mine")
    async def list_my_orgs(user: CurrentUser) -> list[OrgView]:
        return [_to_view(item) for item in await list_organizations(user.user_id)]

    @router.post("/{organization_id}/members", status_code=201)
    async def add_org_member(organization_id: UUID, body: OrgMemberCreate, user: CurrentUser) -> OrgMemberView:
        member = await add_member(organization_id, user.user_id, body.email, body.role)
        return OrgMemberView(user_id=member.user_id, role=member.role)

    @router.patch("/{organization_id}/members/{member_user_id}")
    async def change_member_role(
        organization_id: UUID, member_user_id: UUID, body: OrgMemberRoleUpdate, user: CurrentUser
    ) -> OrgMemberView:
        member = await change_role(organization_id, user.user_id, member_user_id, body.role)
        return OrgMemberView(user_id=member.user_id, role=member.role)

    @router.delete("/{organization_id}/members/{member_user_id}")
    async def deactivate_member(organization_id: UUID, member_user_id: UUID, user: CurrentUser) -> OrgMemberView:
        member = await remove_member(organization_id, user.user_id, member_user_id)
        return OrgMemberView(user_id=member.user_id, role=member.role)

    return router


def _to_view(organization: LegacyOrganization) -> OrgView:
    return OrgView(
        org_id=organization.id,
        name=organization.name,
        owner_user_id=organization.owner_user_id,
        plan=organization.plan,
        retention_days=organization.retention_days,
    )
