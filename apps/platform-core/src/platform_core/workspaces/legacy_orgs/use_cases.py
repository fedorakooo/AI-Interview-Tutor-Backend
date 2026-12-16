"""TEMP(step-5.12): actions of the old routes on top of the new rules."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from uuid import UUID

from platform_core.identity.public import find_account, get_account
from platform_core.workspaces.access import require_access
from platform_core.workspaces.entities import WorkspaceRole
from platform_core.workspaces.errors import MemberNotFoundError
from platform_core.workspaces.invitations.use_cases import normalize_email
from platform_core.workspaces.legacy_orgs.copy import LegacyOrganization, LegacyRole
from platform_core.workspaces.members.membership import join
from platform_core.workspaces.members.use_cases import RemoveMember, change_role
from platform_core.workspaces.policies import permission_over
from platform_core.workspaces.steps import IWorkspaceStep
from platform_core.workspaces.unit_of_work import WorkspacesUnitOfWork


@dataclass(frozen=True)
class LegacyMember:
    user_id: UUID
    role: LegacyRole


class ListLegacyOrganizations:
    def __init__(self, unit_of_work: Callable[[], WorkspacesUnitOfWork]) -> None:
        self._unit_of_work = unit_of_work

    async def __call__(self, user_id: UUID) -> list[LegacyOrganization]:
        async with self._unit_of_work() as uow:
            return await uow.legacy_copy.find_by_member(user_id)


class AddLegacyMember:
    """Adds an existing account without an invitation, as the old route did.

    An account with an unverified address counts as missing: its owner could have registered the address of another
    person, and here nobody opens a link that would prove it.
    """

    def __init__(self, unit_of_work: Callable[[], WorkspacesUnitOfWork], steps: Sequence[IWorkspaceStep]) -> None:
        self._unit_of_work = unit_of_work
        self._steps = steps

    async def __call__(self, workspace_id: UUID, user_id: UUID, email: str, role: LegacyRole) -> LegacyMember:
        new_role = _to_workspace_role(role)
        async with self._unit_of_work() as uow:
            await require_access(workspace_id, user_id, permission_over(new_role), uow)
            found = await find_account(email, uow)
            account = await get_account(found.id, uow, for_update=True) if found else None
            if account is None or not account.is_email_verified:
                raise MemberNotFoundError()
            await require_access(workspace_id, user_id, permission_over(new_role), uow, for_update=True)
            # The person does not need a second seat.
            await uow.invitations.revoke_pending(workspace_id, normalize_email(account.email))
            await join(uow, workspace_id, account.id, new_role, self._steps, actor_user_id=user_id)
            for step in self._steps:
                await step.member_added(workspace_id, account.id, uow)
            await uow.legacy_copy.set_role(workspace_id, account.id, role)
        return LegacyMember(account.id, role)


class ChangeLegacyRole:
    def __init__(self, unit_of_work: Callable[[], WorkspacesUnitOfWork]) -> None:
        self._unit_of_work = unit_of_work

    async def __call__(self, workspace_id: UUID, user_id: UUID, member_user_id: UUID, role: LegacyRole) -> LegacyMember:
        async with self._unit_of_work() as uow:
            await change_role(uow, workspace_id, user_id, member_user_id, _to_workspace_role(role))
            await uow.legacy_copy.set_role(workspace_id, member_user_id, role)
        return LegacyMember(member_user_id, role)


class RemoveLegacyMember:
    def __init__(self, unit_of_work: Callable[[], WorkspacesUnitOfWork], remove_member: RemoveMember) -> None:
        self._unit_of_work = unit_of_work
        self._remove_member = remove_member

    async def __call__(self, workspace_id: UUID, user_id: UUID, member_user_id: UUID) -> LegacyMember:
        await self._remove_member(workspace_id, user_id, member_user_id)
        async with self._unit_of_work() as uow:
            return LegacyMember(member_user_id, await uow.legacy_copy.get_role(workspace_id, member_user_id))


def _to_workspace_role(role: LegacyRole) -> WorkspaceRole:
    return WorkspaceRole.ADMIN if role == LegacyRole.ADMIN else WorkspaceRole.MEMBER
