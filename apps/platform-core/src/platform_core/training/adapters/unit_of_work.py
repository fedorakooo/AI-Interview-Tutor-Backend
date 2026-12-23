from uuid import UUID

from shared_models.interview import InterviewLanguage, InterviewLevel

from platform_core.platform.audit.log import IAuditLog, SqlAlchemyAuditLog
from platform_core.platform.messaging.interfaces import IOutbox
from platform_core.platform.messaging.outbox import SqlAlchemyOutbox
from platform_core.training.adapters.draft_repository import DraftAttemptRepository, InterviewDraftRepository
from platform_core.training.adapters.published_versions import get_published_version
from platform_core.training.adapters.repository import CatalogueRepository, TemplateRepository
from platform_core.training.adapters.runtime_erasure import RuntimeErasureRepository
from platform_core.training.adapters.session_repository import SessionRepository
from platform_core.training.application.interfaces import (
    ICatalogueRepository,
    IDraftAttemptRepository,
    IInterviewDraftRepository,
    IRuntimeErasureRepository,
    ISessionRepository,
    ITemplateRepository,
    ITrainingUnitOfWork,
    PublishedTemplateVersion,
)


class TrainingUnitOfWork(ITrainingUnitOfWork):
    @property
    def templates(self) -> ITemplateRepository:
        return TemplateRepository(self.session)

    @property
    def catalogue(self) -> ICatalogueRepository:
        return CatalogueRepository(self.session)

    @property
    def sessions(self) -> ISessionRepository:
        return SessionRepository(self.session)

    @property
    def runtime_erasures(self) -> IRuntimeErasureRepository:
        return RuntimeErasureRepository(self.session)

    @property
    def interview_drafts(self) -> IInterviewDraftRepository:
        return InterviewDraftRepository(self.session)

    @property
    def draft_attempts(self) -> IDraftAttemptRepository:
        return DraftAttemptRepository(self.session)

    @property
    def audit(self) -> IAuditLog:
        return SqlAlchemyAuditLog(self.session)

    @property
    def outbox(self) -> IOutbox:
        return SqlAlchemyOutbox(self.session)

    async def get_published_version(
        self,
        version_id: UUID,
        workspace_id: UUID,
        *,
        level: InterviewLevel | None,
        language: InterviewLanguage | None,
        accept_archived: bool = False,
    ) -> PublishedTemplateVersion:
        return await get_published_version(
            version_id, workspace_id, self, level=level, language=language, accept_archived=accept_archived
        )
