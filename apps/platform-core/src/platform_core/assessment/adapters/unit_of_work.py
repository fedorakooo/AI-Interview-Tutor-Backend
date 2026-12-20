from platform_core.assessment.adapters.repository import AssessmentRepository, FeedbackRepository
from platform_core.assessment.application.interfaces import (
    IAssessmentRepository,
    IAssessmentUnitOfWork,
    IFeedbackRepository,
)
from platform_core.platform.audit.log import IAuditLog, SqlAlchemyAuditLog
from platform_core.platform.messaging.interfaces import IOutbox
from platform_core.platform.messaging.outbox import SqlAlchemyOutbox


class AssessmentUnitOfWork(IAssessmentUnitOfWork):
    @property
    def assessments(self) -> IAssessmentRepository:
        return AssessmentRepository(self.session)

    @property
    def feedback(self) -> IFeedbackRepository:
        return FeedbackRepository(self.session)

    @property
    def outbox(self) -> IOutbox:
        return SqlAlchemyOutbox(self.session)

    @property
    def audit(self) -> IAuditLog:
        return SqlAlchemyAuditLog(self.session)
