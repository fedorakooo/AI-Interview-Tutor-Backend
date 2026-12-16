from collections.abc import Callable, Sequence
from dataclasses import dataclass
from uuid import UUID

from platform_core.identity.public import Account, get_account, get_accounts
from platform_core.workspaces.access import require_access
from platform_core.workspaces.entities import Member, MemberStatus, WorkspaceAccess, WorkspaceRole
from platform_core.workspaces.errors import MemberNotFoundError, OwnerRequiredError
from platform_core.workspaces.members.membership import leave, record_member_change
from platform_core.workspaces.policies import Permission, permission_over
from platform_core.workspaces.steps import IWorkspaceStep
from platform_core.workspaces.unit_of_work import WorkspacesUnitOfWork


@dataclass(frozen=True)
class MemberProfile:
    member: Member
    account: Account


class ListMembers:
    def __init__(self, unit_of_work: Callable[[], WorkspacesUnitOfWork]) -> None:
        self._unit_of_work = unit_of_work

    async def __call__(self, workspace_id: UUID, user_id: UUID) -> list[MemberProfile]:
        async with self._unit_of_work() as uow:
            await require_access(workspace_id, user_id, Permission.VIEW_MEMBERS, uow)
            members = await uow.workspaces.get_active_members(workspace_id)
            accounts = await get_accounts([member.user_id for member in members], uow)
        return [MemberProfile(item, accounts[item.user_id]) for item in members if item.user_id in accounts]


class ChangeMemberRole:
    def __init__(self, unit_of_work: Callable[[], WorkspacesUnitOfWork]) -> None:
        self._unit_of_work = unit_of_work

    async def __call__(self, workspace_id: UUID, user_id: UUID, member_user_id: UUID, role: WorkspaceRole) -> Member:
        async with self._unit_of_work() as uow:
            return await change_role(uow, workspace_id, user_id, member_user_id, role)


class RemoveMember:
    """The membership stays as an inactive row, and the person loses the access on the next request."""

    def __init__(self, unit_of_work: Callable[[], WorkspacesUnitOfWork], steps: Sequence[IWorkspaceStep]) -> None:
        self._unit_of_work = unit_of_work
        self._steps = steps

    async def __call__(self, workspace_id: UUID, user_id: UUID, member_user_id: UUID) -> Member:
        async with self._unit_of_work() as uow:
            await require_access(workspace_id, user_id, Permission.MANAGE_MEMBERS, uow, for_update=True)
            member = await get_active_member(uow, workspace_id, member_user_id)
            await require_access(workspace_id, user_id, permission_over(member.role), uow)
            if member.role == WorkspaceRole.OWNER:
                raise OwnerRequiredError()
            await leave(uow, member, self._steps, actor_user_id=user_id)
            return member


class TransferOwnership:
    def __init__(self, unit_of_work: Callable[[], WorkspacesUnitOfWork]) -> None:
        self._unit_of_work = unit_of_work

    async def __call__(self, workspace_id: UUID, user_id: UUID, new_owner_user_id: UUID) -> WorkspaceAccess:
        async with self._unit_of_work() as uow:
            await require_access(workspace_id, user_id, Permission.OWN_ORGANIZATION, uow)
            # The new owner cannot delete the account until the transfer is complete.
            if await get_account(new_owner_user_id, uow, for_update=True) is None:
                raise MemberNotFoundError()
            access = await require_access(workspace_id, user_id, Permission.OWN_ORGANIZATION, uow, for_update=True)
            new_owner = await get_active_member(uow, workspace_id, new_owner_user_id)
            if new_owner.user_id == user_id:
                return access
            former_owner = await get_active_member(uow, workspace_id, user_id)
            # In this order, because the database allows only one owner at any moment.
            former_owner.role = WorkspaceRole.ADMIN
            await uow.workspaces.save_member(former_owner)
            new_owner.role = WorkspaceRole.OWNER
            await uow.workspaces.save_member(new_owner)
            access.workspace.owner_user_id = new_owner.user_id
            await uow.workspaces.save(access.workspace)
            record_member_change(
                uow, "workspace.ownership_transferred", new_owner, user_id, former_owner_user_id=str(user_id)
            )
            await uow.legacy_copy.refresh(workspace_id)
            return WorkspaceAccess(access.workspace, former_owner.role)


async def get_active_member(uow: WorkspacesUnitOfWork, workspace_id: UUID, user_id: UUID) -> Member:
    member = await uow.workspaces.get_member(workspace_id, user_id)
    if member is None or member.status != MemberStatus.ACTIVE:
        raise MemberNotFoundError()
    return member


async def change_role(
    uow: WorkspacesUnitOfWork, workspace_id: UUID, user_id: UUID, member_user_id: UUID, role: WorkspaceRole
) -> Member:
    await require_access(workspace_id, user_id, Permission.MANAGE_ADMINS, uow, for_update=True)
    member = await get_active_member(uow, workspace_id, member_user_id)
    if member.role == WorkspaceRole.OWNER:
        raise OwnerRequiredError()
    if member.role != role:
        former_role, member.role = member.role, role
        await uow.workspaces.save_member(member)
        record_member_change(uow, "workspace.member_role_changed", member, user_id, **{"from": former_role, "to": role})
        await uow.legacy_copy.refresh(workspace_id)
    return member
