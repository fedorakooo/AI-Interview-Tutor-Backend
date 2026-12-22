from abc import ABC, abstractmethod
from collections.abc import Collection, Mapping, Sequence
from datetime import date, datetime
from uuid import UUID

from ai_providers import ModelCall
from shared_models.interview import InterviewLanguage, InterviewLevel

from platform_core.learning.catalogue_file import CatalogueSource, SourceCatalogue
from platform_core.learning.entities import (
    LinkResult,
    MatchRequest,
    Source,
    SourceFormat,
    SourceLink,
    TopicMatch,
)
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork


class TopicMatchError(Exception):
    """The model gave no usable answer. A later attempt can succeed."""


class ISourceRepository(ABC):
    @abstractmethod
    async def lock(self) -> None:
        """Let one instance of the application load the catalogue at a time."""

    @abstractmethod
    async def get_version(self) -> int | None: ...

    @abstractmethod
    async def get_entries(self) -> set[CatalogueSource]:
        """Return what is stored, also the hidden links, without the dates of the reviews."""

    @abstractmethod
    async def replace(self, catalogue: SourceCatalogue, now: datetime) -> None:
        """Make the stored sources equal to the file. A known link keeps the state of its check."""

    @abstractmethod
    async def find(
        self, topic_keys: Collection[str], level: InterviewLevel, language: InterviewLanguage
    ) -> dict[str, list[Source]]:
        """Return the visible sources that suit the level. A topic without them is left out."""

    @abstractmethod
    async def find_topic_keys(self, level: InterviewLevel, language: InterviewLanguage) -> set[str]:
        """Return the topics for which ``find`` has sources."""


class ILinkRepository(ABC):
    @abstractmethod
    async def take_due(self, now: datetime) -> SourceLink | None:
        """Lock the visible link that has waited longest. One that another transaction holds is skipped."""

    @abstractmethod
    async def get(self, source_id: UUID) -> SourceLink | None:
        """Lock the link."""

    @abstractmethod
    async def save(self, link: SourceLink) -> None: ...

    @abstractmethod
    async def get_hosts(self) -> set[str]:
        """Return the hosts of the whole catalogue."""

    @abstractmethod
    async def is_another_available_since(self, source_id: UUID, moment: datetime) -> bool: ...


class IPreferenceRepository(ABC):
    @abstractmethod
    async def get(self, user_id: UUID) -> SourceFormat | None: ...

    @abstractmethod
    async def save(self, user_id: UUID, preferred: SourceFormat | None) -> None: ...


class IMatchRepository(ABC):
    @abstractmethod
    async def find(
        self, topic_keys: Collection[str], level: InterviewLevel, language: InterviewLanguage
    ) -> dict[str, TopicMatch]: ...

    @abstractmethod
    async def save(self, matches: Sequence[TopicMatch], now: datetime) -> None: ...

    @abstractmethod
    async def add_request(self, request: MatchRequest) -> None:
        """Do nothing when the session already has one."""

    @abstractmethod
    async def take_due_request(self, now: datetime) -> MatchRequest | None:
        """Lock the longest waiting one. One that another transaction holds is skipped."""

    @abstractmethod
    async def plan_request(self, request: MatchRequest) -> None:
        """Store the time of the next attempt."""

    @abstractmethod
    async def delete_request(self, session_id: UUID) -> bool:
        """Return False when another instance has finished it."""


class IDemandRepository(ABC):
    @abstractmethod
    async def add(
        self, topics: Mapping[str, int], level: InterviewLevel, language: InterviewLanguage, day: date
    ) -> None:
        """Add the number of the new reports to every topic."""


class ILearningUnitOfWork(SqlAlchemyUnitOfWork):
    """Extends the common unit of work, because the functions of the other modules join its transaction."""

    @property
    @abstractmethod
    def sources(self) -> ISourceRepository: ...

    @property
    @abstractmethod
    def links(self) -> ILinkRepository: ...

    @property
    @abstractmethod
    def preferences(self) -> IPreferenceRepository: ...

    @property
    @abstractmethod
    def matches(self) -> IMatchRepository: ...

    @property
    @abstractmethod
    def demand(self) -> IDemandRepository: ...


class ITopicMatcher(ABC):
    @abstractmethod
    async def match(self, titles: Sequence[str], offered: Mapping[str, str], calls: list[ModelCall]) -> dict[int, str]:
        """Ask a model for the closest offered topic of every title. No transaction may be open.

        ``offered`` maps the ids to the names. The answer maps the position of a title to an id. It is not checked, so
        the caller compares it with ``offered``. Every call that may cost money is added to ``calls``, also when this
        method raises TopicMatchError.
        """


class ILinkProbe(ABC):
    @abstractmethod
    async def check(self, url: str, allowed_hosts: Collection[str]) -> LinkResult:
        """Open a link of the catalogue. No transaction may be open. It never raises for a problem of the site."""
