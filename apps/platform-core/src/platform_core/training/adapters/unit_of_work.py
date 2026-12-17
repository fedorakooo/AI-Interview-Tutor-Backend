from platform_core.platform.audit.log import IAuditLog, SqlAlchemyAuditLog
from platform_core.training.adapters.repository import CatalogueRepository, TemplateRepository
from platform_core.training.application.interfaces import (
    ICatalogueRepository,
    ITemplateRepository,
    ITrainingUnitOfWork,
)


class TrainingUnitOfWork(ITrainingUnitOfWork):
    @property
    def templates(self) -> ITemplateRepository:
        return TemplateRepository(self.session)

    @property
    def catalogue(self) -> ICatalogueRepository:
        return CatalogueRepository(self.session)

    @property
    def audit(self) -> IAuditLog:
        return SqlAlchemyAuditLog(self.session)
