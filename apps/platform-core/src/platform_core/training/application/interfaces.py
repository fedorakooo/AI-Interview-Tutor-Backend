from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID

from ai_providers import ModelCall
from contracts.interview import (
    InterviewContext,
    InterviewLanguage,
    InterviewLevel,
    TrainingDuration,
    TrainingTemplateSnapshot,
)

from platform_core.platform.audit.log import IAuditLog
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.platform.messaging.interfaces import IOutbox
from platform_core.training.application.content import CatalogueTemplate, TemplateContent
from platform_core.training.application.generated_draft import GeneratedDraft, GeneratedTexts
from platform_core.training.domain.interview_draft import InterviewDraft
from platform_core.training.domain.session import InterviewSession, SessionSource, SessionStatus
from platform_core.training.domain.template import OrganizationTemplate, TemplateVersion

type Session = InterviewSession[InterviewContext]
type Draft = InterviewDraft[TemplateContent]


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
class ChosenTopic:
    """A topic that another module has chosen. ``reason`` is ready for JSON and stays with the interview."""

    name: str
    reason: Mapping[str, Any]


@dataclass(frozen=True, kw_only=True)
class ChosenTopics:
    """What an interview is about. The first topic is the most important one."""

    title: str
    level: InterviewLevel
    language: InterviewLanguage
    topics: Sequence[ChosenTopic]


@dataclass(frozen=True)
class PublishedTemplateVersion:
    """``snapshot`` holds the level, the language and the duration of the interview."""

    id: UUID
    template_id: UUID
    number: int
    title: str
    is_system: bool
    snapshot: TrainingTemplateSnapshot


@dataclass(frozen=True)
class DraftChoice:
    """The topics that the person keeps from their draft."""

    draft_id: UUID
    topic_ids: frozenset[str]


@dataclass(frozen=True, kw_only=True)
class NewInterviewSession:
    """The interview follows either ``template_version_id`` or ``draft``, which already has a level and a language.

    ``idempotency_key`` belongs to the person and the workspace. ``source`` is empty when the person starts alone.
    ``accept_archived`` lets a source keep its promise after the template went to the archive.
    """

    workspace_id: UUID
    user_id: UUID
    idempotency_key: str
    template_version_id: UUID | None = None
    draft: DraftChoice | None = None
    level: InterviewLevel | None = None
    language: InterviewLanguage | None = None
    cv_id: UUID | None = None
    source: SessionSource | None = None
    accept_archived: bool = False

    def __post_init__(self) -> None:
        if (self.template_version_id is None) == (self.draft is None):
            raise ValueError("Exactly one of template_version_id and draft is needed")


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
    async def create(
        self,
        request: NewInterviewSession,
        uow: SqlAlchemyUnitOfWork,
        *,
        check_new: Callable[[], Awaitable[None]] | None = None,
    ) -> CreatedSession:
        """Create a session and reserve its interview in the transaction of the caller.

        It checks everything itself: the access, the active session, the template, the CV and the limit. After any
        error the caller must roll back. An organization can turn off interviews without a ``source``.

        It locks the account and then the workspace. A caller with rows of its own takes the same locks before them:
        ``get_account(..., for_update=True)``, ``hold_open_workspace``, its rows, and then this method.

        ``check_new`` raises when the caller has a reason of its own against another interview. It runs only for a new
        key and without an active session, so a repeated request still gets the session of the first one.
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
    async def erase_person(self, user_id: UUID, now: datetime) -> list[UUID]:
        """Remove the link to the person and the context with the copy of the CV. Return the changed sessions."""

    @abstractmethod
    async def limit_texts(self, workspace_id: UUID, user_id: UUID, expire_at: datetime) -> list[UUID]:
        """Empty the copy of the CV and set the end of the texts. Return the sessions that had a CV."""

    @abstractmethod
    async def keep_texts(self, workspace_id: UUID, user_id: UUID, now: datetime) -> None:
        """Cancel the end of the texts that has not come yet."""

    @abstractmethod
    async def take_expired_texts(self, now: datetime, limit: int) -> list[UUID]:
        """Mark the texts of these sessions as erased. The caller erases them in the same transaction."""

    @abstractmethod
    async def delete_finished(self, workspace_id: UUID, finished_before: datetime) -> list[UUID]:
        """Delete the sessions with their reports. One that never started counts from its deadline."""

    @abstractmethod
    async def delete(self, session_id: UUID) -> None:
        """Delete the session with its report."""

    @abstractmethod
    async def delete_all(self, workspace_id: UUID) -> list[UUID]: ...


@dataclass(frozen=True)
class RuntimeErasure:
    """A request to erase one session in Interview Runtime, or only its copy of the CV."""

    session_id: UUID
    only_cv: bool
    attempts: int


class IRuntimeErasureRepository(ABC):
    """The sessions whose data must disappear from Interview Runtime."""

    @abstractmethod
    async def add(
        self, session_ids: Collection[UUID], now: datetime, *, user_id: UUID | None = None, only_cv: bool = False
    ) -> None:
        """A full erasure replaces a waiting one of the CV and never the other way round."""

    @abstractmethod
    async def take(self, now: datetime) -> RuntimeErasure | None:
        """Plan the next attempt of the longest waiting one and return it."""

    @abstractmethod
    async def finish(self, erasure: RuntimeErasure) -> None:
        """Do nothing when a full erasure was requested since the attempt."""

    @abstractmethod
    async def has_any(self, user_id: UUID) -> bool: ...


class RuntimeErasureError(Exception):
    """Interview Runtime has not confirmed the erasure."""


class IRuntimeData(ABC):
    @abstractmethod
    async def erase(self, session_id: UUID, *, only_cv: bool) -> None:
        """Ask Interview Runtime over HTTP, so no transaction may be open. Raises RuntimeErasureError."""


class IInterviewDraftRepository(ABC):
    @abstractmethod
    async def get(self, workspace_id: UUID, user_id: UUID, draft_id: UUID) -> Draft | None:
        """Return an expired draft too, until it is deleted."""

    @abstractmethod
    async def add(self, draft: Draft) -> None: ...

    @abstractmethod
    async def delete(self, draft_id: UUID) -> None: ...

    @abstractmethod
    async def delete_expired(self, now: datetime) -> None: ...


class IDraftAttemptRepository(ABC):
    """A caller that counts and adds holds the lock of the account."""

    @abstractmethod
    async def get_latest(self, user_id: UUID, *, since: datetime, skip: int) -> datetime | None:
        """Return the time of the newest attempt after leaving out ``skip`` newer ones."""

    @abstractmethod
    async def add(self, user_id: UUID, attempted_at: datetime) -> None: ...

    @abstractmethod
    async def delete_before(self, moment: datetime) -> None: ...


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
    def runtime_erasures(self) -> IRuntimeErasureRepository: ...

    @property
    @abstractmethod
    def interview_drafts(self) -> IInterviewDraftRepository: ...

    @property
    @abstractmethod
    def draft_attempts(self) -> IDraftAttemptRepository: ...

    @property
    @abstractmethod
    def audit(self) -> IAuditLog: ...

    @property
    @abstractmethod
    def outbox(self) -> IOutbox: ...

    @abstractmethod
    async def get_published_version(
        self,
        version_id: UUID,
        workspace_id: UUID,
        *,
        level: InterviewLevel | None,
        language: InterviewLanguage | None,
        accept_archived: bool = False,
    ) -> PublishedTemplateVersion:
        """Read a version of any template that the workspace may use for a new interview."""


class ITemplateDrafter(ABC):
    @abstractmethod
    async def draft(self, request: DraftRequest, calls: list[ModelCall]) -> GeneratedDraft:
        """Call a model. It can take most of a minute, so no transaction may be open.

        Every call that may cost money is added to ``calls``, also when this method raises.

        Raises DraftUnavailableError for every failure. A text without topics gives a draft without topics.
        """


class ITopicWriter(ABC):
    @abstractmethod
    async def write(self, request: ChosenTopics, calls: list[ModelCall]) -> list[GeneratedTexts]:
        """Word what the interviewer asks about the chosen topics. ``calls`` receives every call of a model.

        A topic can be missing in the answer. Raises DraftUnavailableError.
        """


class IInterviewDrafts(ABC):
    """Lets another module propose an interview about the topics that it has chosen."""

    @abstractmethod
    async def create(self, workspace_id: UUID, user_id: UUID, request: ChosenTopics) -> Draft:
        """Check the access, the usage and the limit of the drafts. The model gets no other choice than the wording.

        Call it without an open transaction, because the model answers slowly. The person starts the interview from the
        draft like from the one of a pasted text.
        """
