from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from platform_core.assessment.domain.assessment import Assessment, AssessmentStatus, Feedback
from platform_core.assessment.domain.report import ReportDetails
from platform_core.assessment.domain.scoring import TopicScore
from platform_core.assessment.domain.session_result import SessionResult
from platform_core.platform.audit.log import IAuditLog
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.platform.messaging.interfaces import IOutbox


@dataclass(frozen=True)
class FeedbackEntry:
    """A complaint with the report that it is about."""

    feedback: Feedback
    assessment: Assessment


class IInterviewResults(ABC):
    @abstractmethod
    async def get(self, session_id: UUID) -> SessionResult:
        """Ask Interview Runtime over HTTP, so no transaction may be open.

        Raises SessionResultNotFoundError or RuntimeUnavailableError.
        """


class IPersonalWords(ABC):
    """Compares a text about people with what they have said, so that the answers never leave Assessment."""

    @abstractmethod
    async def are_in(self, text: str, session_ids: Sequence[UUID]) -> bool:
        """Whether the text repeats a fragment of an answer from these interviews or names an employer from a CV.

        It asks Interview Runtime over HTTP, so no transaction may be open. It checks no access. It raises
        RuntimeUnavailableError when it cannot read every answer, and then the text must not be shown.
        """


class IReportNotifier(ABC):
    @abstractmethod
    async def report_ready(self, assessment: Assessment, uow: SqlAlchemyUnitOfWork) -> None:
        """Tell the person in the transaction of the caller. A repeat for the same report sends nothing."""


class IAssessmentRepository(ABC):
    @abstractmethod
    async def get(self, assessment_id: UUID, *, for_update: bool = False) -> Assessment | None: ...

    @abstractmethod
    async def get_by_session(self, session_id: UUID) -> Assessment | None: ...

    @abstractmethod
    async def find_by_sessions(self, session_ids: Sequence[UUID]) -> dict[UUID, Assessment]:
        """Return the found ones by the id of their session. Check no owner."""

    @abstractmethod
    async def take_due(self, status: AssessmentStatus, now: datetime) -> Assessment | None:
        """Lock the longest waiting one. One that another transaction holds is skipped."""

    @abstractmethod
    async def add(self, assessment: Assessment) -> None:
        """Do nothing when the session already has one."""

    @abstractmethod
    async def save(self, assessment: Assessment) -> None: ...

    @abstractmethod
    async def add_scores(self, assessment_id: UUID, scores: Sequence[TopicScore]) -> None: ...

    @abstractmethod
    async def get_scores(self, assessment_id: UUID) -> list[TopicScore]:
        """Return the topics in the order of the template."""

    @abstractmethod
    async def find_scores(self, assessment_ids: Sequence[UUID]) -> dict[UUID, list[TopicScore]]:
        """Return the topics in the order of the template. A report without scores is left out."""

    @abstractmethod
    async def find_assisted_topics(self, assessment_ids: Sequence[UUID]) -> dict[UUID, frozenset[str]]:
        """Return the ids of the topics with an answer after a hint. The hints are deleted together with the texts."""

    @abstractmethod
    async def get_details(self, assessment_id: UUID) -> ReportDetails | None: ...

    @abstractmethod
    async def find_details(self, assessment_ids: Sequence[UUID]) -> dict[UUID, ReportDetails]: ...

    @abstractmethod
    async def save_details(self, assessment_id: UUID, details: ReportDetails) -> None: ...

    @abstractmethod
    async def erase_person(self, user_id: UUID, now: datetime) -> None:
        """Keep the scores without the person and delete everything else. A report in work ends."""

    @abstractmethod
    async def erase_texts(self, session_ids: Sequence[UUID], now: datetime) -> None:
        """Keep the scores and the person and delete the quotes, the texts and the complaints. A report in work ends."""


class IFeedbackRepository(ABC):
    @abstractmethod
    async def save(self, feedback: Feedback) -> UUID:
        """Store the only complaint about this report and return its id. A replaced one keeps its first id."""

    @abstractmethod
    async def get(self, feedback_id: UUID) -> FeedbackEntry | None: ...

    @abstractmethod
    async def get_by_assessment(self, assessment_id: UUID) -> Feedback | None: ...

    @abstractmethod
    async def find(self, *, limit: int, offset: int) -> tuple[list[FeedbackEntry], int]:
        """Return the complaints of every workspace, the newest first, and their total number."""


class IAssessmentUnitOfWork(SqlAlchemyUnitOfWork):
    """Extends the common unit of work, because the functions of the other modules join its transaction."""

    @property
    @abstractmethod
    def assessments(self) -> IAssessmentRepository: ...

    @property
    @abstractmethod
    def feedback(self) -> IFeedbackRepository: ...

    @property
    @abstractmethod
    def outbox(self) -> IOutbox: ...

    @property
    @abstractmethod
    def audit(self) -> IAuditLog: ...
