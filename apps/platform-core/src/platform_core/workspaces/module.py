"""Wires the module by hand."""

from collections.abc import Sequence
from dataclasses import dataclass

from fastapi import APIRouter
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from platform_core.identity.public import IAccountDeletionStep, IRegistrationStep
from platform_core.platform.http.errors import ErrorTable
from platform_core.workspaces.account_steps import CreatePersonalWorkspace, DeletePersonalWorkspace, LeaveWorkspaces
from platform_core.workspaces.errors import WORKSPACE_ERRORS
from platform_core.workspaces.invitations.routes import create_invitations_router
from platform_core.workspaces.invitations.use_cases import (
    AcceptInvitation,
    CreateInvitation,
    ListInvitations,
    RevokeInvitation,
)
from platform_core.workspaces.legacy_orgs.routes import create_legacy_orgs_router
from platform_core.workspaces.legacy_orgs.use_cases import (
    AddLegacyMember,
    ChangeLegacyRole,
    ListLegacyOrganizations,
    RemoveLegacyMember,
)
from platform_core.workspaces.members.routes import create_members_router
from platform_core.workspaces.members.use_cases import ChangeMemberRole, ListMembers, RemoveMember, TransferOwnership
from platform_core.workspaces.organizations.routes import create_organizations_router
from platform_core.workspaces.organizations.use_cases import (
    CloseOrganization,
    CreateOrganization,
    GetWorkspace,
    ListWorkspaces,
    UpdateWorkspace,
)
from platform_core.workspaces.steps import IInvitationSender, IWorkspaceStep
from platform_core.workspaces.unit_of_work import WorkspacesUnitOfWork


@dataclass(frozen=True)
class WorkspacesModule:
    router: APIRouter
    errors: ErrorTable
    registration_step: IRegistrationStep
    deletion_step: IAccountDeletionStep
    last_deletion_step: IAccountDeletionStep


def build_workspaces(
    session_factory: async_sessionmaker[AsyncSession],
    invitation_sender: IInvitationSender,
    steps: Sequence[IWorkspaceStep] = (),
) -> WorkspacesModule:
    def unit_of_work() -> WorkspacesUnitOfWork:
        return WorkspacesUnitOfWork(session_factory)

    create_organization = CreateOrganization(unit_of_work, steps)
    remove_member = RemoveMember(unit_of_work, steps)

    router = APIRouter(prefix="/api/v1")
    for item in (
        create_organizations_router(
            ListWorkspaces(unit_of_work),
            create_organization,
            GetWorkspace(unit_of_work),
            UpdateWorkspace(unit_of_work),
            CloseOrganization(unit_of_work, steps),
        ),
        create_members_router(
            ListMembers(unit_of_work), ChangeMemberRole(unit_of_work), remove_member, TransferOwnership(unit_of_work)
        ),
        create_invitations_router(
            CreateInvitation(unit_of_work, steps, invitation_sender),
            ListInvitations(unit_of_work),
            RevokeInvitation(unit_of_work),
            AcceptInvitation(unit_of_work, steps),
        ),
        create_legacy_orgs_router(
            create_organization,
            ListLegacyOrganizations(unit_of_work),
            AddLegacyMember(unit_of_work, steps),
            ChangeLegacyRole(unit_of_work),
            RemoveLegacyMember(unit_of_work, remove_member),
        ),
    ):
        router.include_router(item)
    return WorkspacesModule(
        router=router,
        errors=WORKSPACE_ERRORS,
        registration_step=CreatePersonalWorkspace(steps),
        deletion_step=LeaveWorkspaces(steps),
        last_deletion_step=DeletePersonalWorkspace(),
    )
