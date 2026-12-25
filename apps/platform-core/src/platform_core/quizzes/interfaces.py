from abc import ABC, abstractmethod
from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from platform_core.platform.audit.log import IAuditLog
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.platform.messaging.interfaces import IOutbox
from platform_core.platform.pagination import Cursor
from platform_core.quizzes.entities import Attempt, Question, QuestionProgress, Quiz, QuizProgress


class IQuizRepository(ABC):
    """A caller that changes the questions or adds an attempt holds the lock of the quiz."""

    @abstractmethod
    async def get(self, quiz_id: UUID, *, for_update: bool = False) -> Quiz | None: ...

    @abstractmethod
    async def get_by_key(self, workspace_id: UUID, user_id: UUID, key: str) -> Quiz | None: ...

    @abstractmethod
    async def find_own(
        self, workspace_id: UUID, user_id: UUID, *, limit: int | None = None, after: Cursor | None = None
    ) -> list[Quiz]:
        """Return the quizzes of one person, the newest first."""

    @abstractmethod
    async def read_progress(self, quizzes: Sequence[Quiz]) -> list[QuizProgress]:
        """Return the quizzes in the same order with all their questions and attempts."""

    @abstractmethod
    async def find_due_flashcards(
        self, workspace_id: UUID, user_id: UUID, now: datetime, limit: int
    ) -> list[QuestionProgress]:
        """Return the flashcards whose day has come, from the longest waiting one."""

    @abstractmethod
    async def take_overdue(self, now: datetime) -> Quiz | None:
        """Lock one quiz that the worker has not written in time. The rows that others hold are skipped."""

    @abstractmethod
    async def add(self, quiz: Quiz) -> None: ...

    @abstractmethod
    async def save(self, quiz: Quiz) -> None: ...

    @abstractmethod
    async def add_questions(self, questions: Sequence[Question]) -> None: ...

    @abstractmethod
    async def save_review(self, question: Question) -> None: ...

    @abstractmethod
    async def delete(self, quiz_id: UUID) -> None: ...

    @abstractmethod
    async def delete_of_person(self, user_id: UUID) -> list[UUID]:
        """Delete the quizzes in all workspaces and return the ones that were still in work."""

    @abstractmethod
    async def delete_from_workspace(
        self, workspace_id: UUID, *, before: datetime | None = None, user_ids: Sequence[UUID] | None = None
    ) -> int:
        """Delete the quizzes that were created before this moment, or those of these people, or all."""


class IAttemptRepository(ABC):
    @abstractmethod
    async def get(self, attempt_id: UUID, *, for_update: bool = False) -> Attempt | None: ...

    @abstractmethod
    async def take_overdue(self, now: datetime) -> Attempt | None: ...

    @abstractmethod
    async def add(self, attempt: Attempt) -> None: ...

    @abstractmethod
    async def save(self, attempt: Attempt) -> None: ...


class IQuizzesUnitOfWork(SqlAlchemyUnitOfWork):
    """Extends the common unit of work, because the functions of the other modules join its transaction."""

    @property
    @abstractmethod
    def quizzes(self) -> IQuizRepository: ...

    @property
    @abstractmethod
    def attempts(self) -> IAttemptRepository: ...

    @property
    @abstractmethod
    def outbox(self) -> IOutbox: ...

    @property
    @abstractmethod
    def audit(self) -> IAuditLog: ...
