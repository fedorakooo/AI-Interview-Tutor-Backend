from collections.abc import Callable
from dataclasses import dataclass
from typing import Final
from uuid import UUID

from platform_core.platform.clock import Clock
from platform_core.platform.pagination import Cursor
from platform_core.quizzes.answering import read_own_quiz
from platform_core.quizzes.entities import QuestionProgress, QuizProgress, QuizStatus
from platform_core.quizzes.errors import QuizInWorkError, QuizKeptByOrganizationError
from platform_core.quizzes.interfaces import IQuizzesUnitOfWork
from platform_core.workspaces.public import Permission, WorkspaceKind, require_access

MAX_REVIEWS: Final = 50


@dataclass(frozen=True)
class QuizPage:
    items: list[QuizProgress]
    next_cursor: str | None


class ReadQuizzes:
    """Every person sees only their own quizzes. The owner and the admins of an organization see none of the others."""

    def __init__(self, unit_of_work: Callable[[], IQuizzesUnitOfWork], clock: Clock) -> None:
        self._unit_of_work = unit_of_work
        self._clock = clock

    async def get(self, workspace_id: UUID, user_id: UUID, quiz_id: UUID) -> QuizProgress:
        async with self._unit_of_work() as uow:
            await require_access(workspace_id, user_id, Permission.VIEW, uow)
            return await read_own_quiz(workspace_id, user_id, quiz_id, uow)

    async def get_page(self, workspace_id: UUID, user_id: UUID, *, limit: int, after: Cursor | None) -> QuizPage:
        async with self._unit_of_work() as uow:
            await require_access(workspace_id, user_id, Permission.VIEW, uow)
            found = await uow.quizzes.find_own(workspace_id, user_id, limit=limit + 1, after=after)
            items = await uow.quizzes.read_progress(found[:limit])
        last = items[-1].quiz if len(found) > limit else None
        return QuizPage(items, Cursor(last.created_at, last.id).encode() if last else None)

    async def find_reviews(self, workspace_id: UUID, user_id: UUID) -> list[QuestionProgress]:
        async with self._unit_of_work() as uow:
            await require_access(workspace_id, user_id, Permission.VIEW, uow)
            return await uow.quizzes.find_due_flashcards(workspace_id, user_id, self._clock(), MAX_REVIEWS)


class DeleteQuiz:
    """A person deletes a quiz of the personal workspace. It still counts as used.

    A quiz in work stays until its result, which is at most two timeouts away. If its deletion returned the use, a
    person could make the model write quizzes without a limit, and if it did not, a failure would cost the use.
    """

    def __init__(self, unit_of_work: Callable[[], IQuizzesUnitOfWork]) -> None:
        self._unit_of_work = unit_of_work

    async def __call__(self, workspace_id: UUID, user_id: UUID, quiz_id: UUID) -> None:
        async with self._unit_of_work() as uow:
            access = await require_access(workspace_id, user_id, Permission.VIEW, uow)
            if access.workspace.kind != WorkspaceKind.PERSONAL:
                raise QuizKeptByOrganizationError()
            found = await read_own_quiz(workspace_id, user_id, quiz_id, uow, for_update=True)
            if found.quiz.status == QuizStatus.GENERATING:
                raise QuizInWorkError()
            await uow.quizzes.delete(quiz_id)
            uow.audit.record(
                "quiz.deleted",
                actor_user_id=user_id,
                target_type="quiz",
                target_id=quiz_id,
                workspace_id=workspace_id,
            )
