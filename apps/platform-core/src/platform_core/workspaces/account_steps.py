"""What happens to the workspaces when an account appears and when it is deleted."""

from collections.abc import Sequence
from datetime import UTC, datetime
from uuid import UUID

from platform_core.identity.public import IAccountDeletionStep, IRegistrationStep, get_account
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.workspaces.entities import MemberStatus, Workspace, WorkspaceKind, WorkspaceRole
from platform_core.workspaces.members.membership import leave
from platform_core.workspaces.policies import PERSONAL_WORKSPACE_NAME
from platform_core.workspaces.steps import IWorkspaceStep
from platform_core.workspaces.unit_of_work import WorkspacesUnitOfWork


class CreatePersonalWorkspace(IRegistrationStep):
    def __init__(self, steps: Sequence[IWorkspaceStep]) -> None:
        self._steps = steps

    async def run(self, user_id: UUID, uow: SqlAlchemyUnitOfWork) -> None:
        workspace = Workspace(
            kind=WorkspaceKind.PERSONAL,
            name=PERSONAL_WORKSPACE_NAME,
            owner_user_id=user_id,
            created_at=datetime.now(UTC),
            personal_features_enabled=True,
        )
        await WorkspacesUnitOfWork.sharing(uow).workspaces.add(workspace)
        for step in self._steps:
            await step.workspace_created(workspace, uow)


class LeaveWorkspaces(IAccountDeletionStep):
    """Ends the memberships and forgets the invitations to the address of the account.

    The owner of an organization must transfer or close it first. A closed one keeps its owner until its data is
    erased.
    """

    def __init__(self, steps: Sequence[IWorkspaceStep]) -> None:
        self._steps = steps

    async def is_allowed(self, user_id: UUID, uow: SqlAlchemyUnitOfWork) -> bool:
        return not await WorkspacesUnitOfWork.sharing(uow).workspaces.owns_organization(user_id)

    async def run(self, user_id: UUID, uow: SqlAlchemyUnitOfWork) -> None:
        own = WorkspacesUnitOfWork.sharing(uow)
        joined = {
            access.workspace.id
            for access in await own.workspaces.find_by_member(user_id)
            if access.role != WorkspaceRole.OWNER
        }
        # Two deletions in one organization must lock the workspaces in the same order.
        for workspace_id in sorted(joined):
            await own.workspaces.get(workspace_id, for_update=True)
            member = await own.workspaces.get_member(workspace_id, user_id)
            is_owner = member is not None and member.role == WorkspaceRole.OWNER
            if member is not None and member.status == MemberStatus.ACTIVE and not is_owner:
                await leave(own, member, self._steps, actor_user_id=user_id)
        if account := await get_account(user_id, uow):
            await own.invitations.delete_by_email(account.email)


class DeletePersonalWorkspace(IAccountDeletionStep):
    """The last step. The rows of the other modules disappear with the workspace, so they must have noted before what
    has to be erased outside the database."""

    async def run(self, user_id: UUID, uow: SqlAlchemyUnitOfWork) -> None:
        await WorkspacesUnitOfWork.sharing(uow).workspaces.delete_personal(user_id)
