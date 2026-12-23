from platform_core.knowledge.interfaces import IKnowledgeUnitOfWork, IProfileRepository
from platform_core.knowledge.repository import ProfileRepository


class KnowledgeUnitOfWork(IKnowledgeUnitOfWork):
    @property
    def profiles(self) -> IProfileRepository:
        return ProfileRepository(self.session)
