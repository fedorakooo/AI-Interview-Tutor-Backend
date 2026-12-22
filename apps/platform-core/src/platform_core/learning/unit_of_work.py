from platform_core.learning.interfaces import (
    IDemandRepository,
    ILearningUnitOfWork,
    ILinkRepository,
    IMatchRepository,
    IPreferenceRepository,
    ISourceRepository,
)
from platform_core.learning.repository import (
    DemandRepository,
    LinkRepository,
    MatchRepository,
    PreferenceRepository,
    SourceRepository,
)


class LearningUnitOfWork(ILearningUnitOfWork):
    @property
    def sources(self) -> ISourceRepository:
        return SourceRepository(self.session)

    @property
    def links(self) -> ILinkRepository:
        return LinkRepository(self.session)

    @property
    def preferences(self) -> IPreferenceRepository:
        return PreferenceRepository(self.session)

    @property
    def matches(self) -> IMatchRepository:
        return MatchRepository(self.session)

    @property
    def demand(self) -> IDemandRepository:
        return DemandRepository(self.session)
