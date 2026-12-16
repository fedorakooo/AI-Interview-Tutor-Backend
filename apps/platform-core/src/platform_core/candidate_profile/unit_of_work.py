from platform_core.candidate_profile.interfaces import (
    ICvFileDeletionRepository,
    ICvRepository,
    ILegacyCvResultRepository,
)
from platform_core.candidate_profile.repository import (
    CvFileDeletionRepository,
    CvRepository,
    LegacyCvResultRepository,
)
from platform_core.platform.audit.log import IAuditLog, SqlAlchemyAuditLog
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.platform.messaging.interfaces import IOutbox
from platform_core.platform.messaging.outbox import SqlAlchemyOutbox


class CandidateProfileUnitOfWork(SqlAlchemyUnitOfWork):
    @property
    def cvs(self) -> ICvRepository:
        return CvRepository(self.session)

    @property
    def file_deletions(self) -> ICvFileDeletionRepository:
        return CvFileDeletionRepository(self.session)

    @property
    def legacy_results(self) -> ILegacyCvResultRepository:
        """TEMP(step-5.12): the CVs of the hiring flow."""
        return LegacyCvResultRepository(self.session)

    @property
    def outbox(self) -> IOutbox:
        return SqlAlchemyOutbox(self.session)

    @property
    def audit(self) -> IAuditLog:
        return SqlAlchemyAuditLog(self.session)
