from uuid import UUID

from platform_core.candidate_profile.policies import user_prefix
from platform_core.candidate_profile.unit_of_work import CandidateProfileUnitOfWork
from platform_core.identity.public import IAccountDeletionStep
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.workspaces.public import Invitation, IWorkspaceStep, Workspace


class DeleteCvsOfAccount(IAccountDeletionStep):
    """Runs before the personal workspace is deleted, because the rows hold the keys of the files."""

    async def run(self, user_id: UUID, uow: SqlAlchemyUnitOfWork) -> None:
        await CandidateProfileUnitOfWork.sharing(uow).cvs.delete(user_id=user_id)

    async def is_finished(self, user_id: UUID, uow: SqlAlchemyUnitOfWork) -> bool:
        return not await CandidateProfileUnitOfWork.sharing(uow).file_deletions.has_any(user_prefix(user_id))


class DeleteCvsOfFormerMember(IWorkspaceStep):
    """The CV of a person who left an organization is deleted at once."""

    async def workspace_created(self, workspace: Workspace, uow: SqlAlchemyUnitOfWork) -> None: ...

    async def workspace_closed(self, workspace_id: UUID, user_id: UUID, uow: SqlAlchemyUnitOfWork) -> None:
        """Step 5.10 deletes the data of a closed organization after 30 days."""

    async def invitation_created(self, invitation: Invitation, uow: SqlAlchemyUnitOfWork) -> None: ...

    async def member_joined(self, workspace_id: UUID, user_id: UUID, uow: SqlAlchemyUnitOfWork) -> None: ...

    async def member_added(self, workspace_id: UUID, user_id: UUID, uow: SqlAlchemyUnitOfWork) -> None: ...

    async def member_left(self, workspace_id: UUID, user_id: UUID, uow: SqlAlchemyUnitOfWork) -> None:
        await CandidateProfileUnitOfWork.sharing(uow).cvs.delete(user_id=user_id, workspace_id=workspace_id)
