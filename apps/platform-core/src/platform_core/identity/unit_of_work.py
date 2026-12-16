from platform_core.identity.interfaces import IConsentRepository, IIdentityUnitOfWork, IUserRepository
from platform_core.identity.repository import ConsentRepository, UserRepository
from platform_core.platform.audit.log import IAuditLog, SqlAlchemyAuditLog
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.platform.messaging.interfaces import IOutbox
from platform_core.platform.messaging.outbox import SqlAlchemyOutbox


class IdentityUnitOfWork(SqlAlchemyUnitOfWork, IIdentityUnitOfWork):
    @property
    def users(self) -> IUserRepository:
        return UserRepository(self.session)

    @property
    def consents(self) -> IConsentRepository:
        return ConsentRepository(self.session)

    @property
    def outbox(self) -> IOutbox:
        return SqlAlchemyOutbox(self.session)

    @property
    def audit(self) -> IAuditLog:
        return SqlAlchemyAuditLog(self.session)
