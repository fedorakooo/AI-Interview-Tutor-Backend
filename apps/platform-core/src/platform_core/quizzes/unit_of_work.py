from platform_core.platform.audit.log import IAuditLog, SqlAlchemyAuditLog
from platform_core.platform.messaging.interfaces import IOutbox
from platform_core.platform.messaging.outbox import SqlAlchemyOutbox
from platform_core.quizzes.interfaces import IAttemptRepository, IQuizRepository, IQuizzesUnitOfWork
from platform_core.quizzes.repository import AttemptRepository, QuizRepository


class QuizzesUnitOfWork(IQuizzesUnitOfWork):
    @property
    def quizzes(self) -> IQuizRepository:
        return QuizRepository(self.session)

    @property
    def attempts(self) -> IAttemptRepository:
        return AttemptRepository(self.session)

    @property
    def outbox(self) -> IOutbox:
        return SqlAlchemyOutbox(self.session)

    @property
    def audit(self) -> IAuditLog:
        return SqlAlchemyAuditLog(self.session)
