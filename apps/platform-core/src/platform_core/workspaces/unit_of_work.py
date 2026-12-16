from platform_core.platform.audit.log import IAuditLog, SqlAlchemyAuditLog
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.workspaces.interfaces import IInvitationRepository, IWorkspaceRepository
from platform_core.workspaces.legacy_orgs.copy import LegacyOrganizationCopy
from platform_core.workspaces.repository import InvitationRepository, WorkspaceRepository


class WorkspacesUnitOfWork(SqlAlchemyUnitOfWork):
    @property
    def workspaces(self) -> IWorkspaceRepository:
        return WorkspaceRepository(self.session)

    @property
    def invitations(self) -> IInvitationRepository:
        return InvitationRepository(self.session)

    @property
    def audit(self) -> IAuditLog:
        return SqlAlchemyAuditLog(self.session)

    @property
    def legacy_copy(self) -> LegacyOrganizationCopy:
        """TEMP(step-5.12): the tables that the hiring flow reads."""
        return LegacyOrganizationCopy(self.session)
