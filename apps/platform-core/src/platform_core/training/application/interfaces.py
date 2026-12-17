from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID

from shared_models.interview import (
    InterviewContext,
    InterviewLanguage,
    InterviewLevel,
    TrainingDuration,
    TrainingTemplateSnapshot,
)

from platform_core.platform.audit.log import IAuditLog
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.training.application.content import CatalogueTemplate, TemplateContent
from platform_core.training.application.generated_draft import GeneratedDraft
from platform_core.training.domain.session import InterviewSession, SessionSource, SessionStatus
from platform_core.training.domain.template import OrganizationTemplate, TemplateVersion

type Session = InterviewSession[InterviewContext]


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


@dataclass(frozen=True)
class PublishedTemplateVersion:
    """``snapshot`` holds the level, the language and the duration of the interview."""

    id: UUID
    template_id: UUID
    number: int
    title: str
    is_system: bool
    snapshot: TrainingTemplateSnapshot


@dataclass(frozen=True, kw_only=True)
class NewInterviewSession:
    """``idempotency_key`` belongs to the person and the workspace. ``source`` is empty when the person starts alone."""

    workspace_id: UUID
    user_id: UUID
    idempotency_key: str
    template_version_id: UUID
    level: InterviewLevel | None = None
    language: InterviewLanguage | None = None
    cv_id: UUID | None = None
    source: SessionSource | None = None


@dataclass(frozen=True, kw_only=True)
class CreatedSession:
    """``is_new`` is false when the key has already created this session, whose status may have changed since."""

    id: UUID
    status: SessionStatus
    title: str
    template_version_id: UUID | None
    created_at: datetime
    start_deadline: datetime
    is_new: bool


@dataclass(frozen=True)
class ConnectionToken:
    token: str = field(repr=False)
    expires_at: datetime


class IInterviewSessions(ABC):
    @abstractmethod
    async def create(self, request: NewInterviewSession, uow: SqlAlchemyUnitOfWork) -> CreatedSession:
        """Create a session and reserve its interview in the transaction of the caller.

        It checks everything itself: the access, the active session, the template, the CV and the limit. After any
        error the caller must roll back. An organization can turn off interviews without a ``source``.

        It locks the account and then the workspace. A caller with rows of its own takes the same locks before them:
        ``get_account(..., for_update=True)``, ``hold_open_workspace``, its rows, and then this method.
        """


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


class ISessionRepository(ABC):
    @abstractmethod
    async def get(self, session_id: UUID, *, for_update: bool = False) -> Session | None:
        """Check no owner. The caller compares the workspace and the person."""

    @abstractmethod
    async def get_by_key(self, workspace_id: UUID, user_id: UUID, idempotency_key: str) -> Session | None: ...

    @abstractmethod
    async def get_active_id(self, workspace_id: UUID, user_id: UUID) -> UUID | None: ...

    @abstractmethod
    async def take_overdue(self, deadline_before: datetime) -> Session | None:
        """Lock the oldest session that has not started in time. A session that another transaction holds is skipped."""

    @abstractmethod
    async def add(self, session: Session) -> None: ...

    @abstractmethod
    async def save(self, session: Session) -> None:
        """Store the status and the times. Nothing else of a session changes."""

    @abstractmethod
    async def erase_person(self, user_id: UUID) -> None:
        """Remove the link to the person and the context with the copy of the CV."""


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
    def sessions(self) -> ISessionRepository: ...

    @property
    @abstractmethod
    def audit(self) -> IAuditLog: ...

    @abstractmethod
    async def get_published_version(
        self, version_id: UUID, workspace_id: UUID, *, level: InterviewLevel | None, language: InterviewLanguage | None
    ) -> PublishedTemplateVersion:
        """Read a version of any template that the workspace may use for a new interview."""


class ITemplateDrafter(ABC):
    @abstractmethod
    async def draft(self, request: DraftRequest) -> GeneratedDraft:
        """Call a model. It can take most of a minute, so no transaction may be open.

        Raises DraftUnavailableError, or EmptyDraftError when the provider refuses the text.
        """
