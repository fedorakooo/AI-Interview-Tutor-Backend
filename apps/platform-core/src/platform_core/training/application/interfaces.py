from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from uuid import UUID

from shared_models.interview import InterviewLanguage, InterviewLevel, TrainingDuration

from platform_core.platform.audit.log import IAuditLog
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.training.application.content import CatalogueTemplate, TemplateContent
from platform_core.training.application.generated_draft import GeneratedDraft
from platform_core.training.domain.template import OrganizationTemplate, TemplateVersion


@dataclass(frozen=True)
class TemplateDetails:
    """A template of an organization with its latest version."""

    template: OrganizationTemplate[TemplateContent]
    current: TemplateVersion[TemplateContent] | None


@dataclass(frozen=True)
class CatalogueEntry:
    """A system template with its latest version."""

    key: str
    current: TemplateVersion[CatalogueTemplate]


@dataclass(frozen=True)
class DraftRequest:
    """A person pastes ``text`` from anywhere, so nothing in it may act as an instruction."""

    text: str = field(repr=False)
    level: InterviewLevel
    language: InterviewLanguage
    duration_minutes: TrainingDuration | None = None


class ITemplateRepository(ABC):
    """The templates of the organizations. Every method takes the workspace, so a foreign template looks missing."""

    @abstractmethod
    async def get(
        self, workspace_id: UUID, template_id: UUID, *, for_update: bool = False
    ) -> OrganizationTemplate[TemplateContent] | None: ...

    @abstractmethod
    async def find(self, workspace_id: UUID) -> list[TemplateDetails]:
        """Return every template of the workspace, the newest first."""

    @abstractmethod
    async def get_version(
        self, workspace_id: UUID, template_id: UUID, number: int
    ) -> TemplateVersion[TemplateContent] | None: ...

    @abstractmethod
    async def add(self, template: OrganizationTemplate[TemplateContent]) -> None: ...

    @abstractmethod
    async def save(self, template: OrganizationTemplate[TemplateContent]) -> None: ...

    @abstractmethod
    async def add_version(self, version: TemplateVersion[TemplateContent]) -> None: ...


class ICatalogueRepository(ABC):
    """The system templates. They belong to no workspace, and only the files of the catalogue change them."""

    @abstractmethod
    async def lock(self) -> None:
        """Let one instance of the application load the files at a time."""

    @abstractmethod
    async def find(self) -> list[CatalogueEntry]: ...

    @abstractmethod
    async def add(self, key: str) -> UUID: ...

    @abstractmethod
    async def add_version(self, version: TemplateVersion[CatalogueTemplate]) -> None: ...


class ITrainingUnitOfWork(SqlAlchemyUnitOfWork):
    """Extends the common unit of work, because the functions of Workspaces join its transaction."""

    @property
    @abstractmethod
    def templates(self) -> ITemplateRepository: ...

    @property
    @abstractmethod
    def catalogue(self) -> ICatalogueRepository: ...

    @property
    @abstractmethod
    def audit(self) -> IAuditLog: ...


class ITemplateDrafter(ABC):
    @abstractmethod
    async def draft(self, request: DraftRequest) -> GeneratedDraft:
        """Call a model. It can take most of a minute, so no transaction may be open.

        Raises DraftUnavailableError, or EmptyDraftError when the provider refuses the text.
        """
