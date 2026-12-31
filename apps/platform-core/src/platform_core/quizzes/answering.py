import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from uuid import UUID

from contracts.messaging.quiz_events import QuizQuestionType

from platform_core.platform.clock import Clock
from platform_core.quizzes.entities import (
    Answer,
    Attempt,
    AttemptStatus,
    FlashcardRating,
    QuestionProgress,
    QuizProgress,
)
from platform_core.quizzes.errors import (
    AnswerNotExpectedError,
    AttemptNotRateableError,
    QuizNotFoundError,
)
from platform_core.quizzes.grading import check_answer, grade_choices, grade_flashcard, plan_review
from platform_core.quizzes.interfaces import IQuizzesUnitOfWork
from platform_core.quizzes.worker_requests import WorkerRequests
from platform_core.training.public import IdempotencyConflictError
from platform_core.workspaces.public import Permission, require_access


@dataclass(frozen=True, kw_only=True)
class NewAttempt:
    workspace_id: UUID
    user_id: UUID
    quiz_id: UUID
    question_id: UUID
    idempotency_key: str
    answer: Answer = field(repr=False)


@dataclass(frozen=True)
class Answered:
    """``attempt`` is the one that the request is about, also when the question has a later one."""

    progress: QuestionProgress
    attempt: Attempt
    is_new: bool = True


class SubmitAnswer:
    """Grades the choices at once. An open answer goes to the worker, and a flashcard waits for its rating."""

    def __init__(self, unit_of_work: Callable[[], IQuizzesUnitOfWork], requests: WorkerRequests, clock: Clock) -> None:
        self._unit_of_work = unit_of_work
        self._requests = requests
        self._clock = clock

    async def __call__(self, new: NewAttempt) -> Answered:
        async with self._unit_of_work() as uow:
            await require_access(new.workspace_id, new.user_id, Permission.TAKE_INTERVIEWS, uow)
            quiz = await read_own_quiz(new.workspace_id, new.user_id, new.quiz_id, uow, for_update=True)
            progress = next((item for item in quiz.questions if item.question.id == new.question_id), None)
            if progress is None:
                raise QuizNotFoundError()

            request_hash = _hash_answer(new.answer)
            for item in progress.attempts:
                if item.idempotency_key == new.idempotency_key:
                    if item.request_hash != request_hash:
                        raise IdempotencyConflictError()
                    return Answered(progress, item, is_new=False)

            now, question = self._clock(), progress.question
            check_answer(question, new.answer)
            if not progress.accepts_answer(now):
                raise AnswerNotExpectedError()
            attempt = Attempt(
                quiz_id=new.quiz_id,
                question_id=question.id,
                idempotency_key=new.idempotency_key,
                request_hash=request_hash,
                answer=new.answer,
                status=AttemptStatus.CHECKING,
                created_at=now,
            )
            if question.type == QuizQuestionType.FLASHCARD:
                attempt.status = AttemptStatus.AWAITING_RATING
            elif question.type == QuizQuestionType.OPEN_QUESTION:
                attempt.task.request(now)
            else:
                attempt.finish(now, grade_choices(question, new.answer.choice_ids))
            await uow.attempts.add(attempt)
            if attempt.status == AttemptStatus.CHECKING:
                await self._requests.check(attempt, uow)
        return Answered(replace(progress, attempts=[*progress.attempts, attempt]), attempt)


class RateFlashcard:
    """The rating sets the day of the next review. The same rating again changes nothing."""

    def __init__(self, unit_of_work: Callable[[], IQuizzesUnitOfWork], clock: Clock) -> None:
        self._unit_of_work = unit_of_work
        self._clock = clock

    async def __call__(
        self, workspace_id: UUID, user_id: UUID, quiz_id: UUID, attempt_id: UUID, rating: FlashcardRating
    ) -> Answered:
        async with self._unit_of_work() as uow:
            await require_access(workspace_id, user_id, Permission.TAKE_INTERVIEWS, uow)
            quiz = await read_own_quiz(workspace_id, user_id, quiz_id, uow, for_update=True)
            for progress in quiz.questions:
                for attempt in progress.attempts:
                    if attempt.id == attempt_id:
                        return await self._rate(progress, attempt, rating, uow)
        raise QuizNotFoundError()

    async def _rate(
        self, progress: QuestionProgress, attempt: Attempt, rating: FlashcardRating, uow: IQuizzesUnitOfWork
    ) -> Answered:
        if attempt.rating == rating:
            return Answered(progress, attempt, is_new=False)
        if attempt.status != AttemptStatus.AWAITING_RATING:
            raise AttemptNotRateableError()
        now = self._clock()
        attempt.rating = rating
        attempt.finish(now, grade_flashcard(rating))
        progress.question.review_at = plan_review(rating, now)
        await uow.attempts.save(attempt)
        await uow.quizzes.save_review(progress.question)
        return Answered(progress, attempt)


async def read_own_quiz(
    workspace_id: UUID, user_id: UUID, quiz_id: UUID, uow: IQuizzesUnitOfWork, *, for_update: bool = False
) -> QuizProgress:
    """The caller has checked the access to the workspace. A quiz of another person looks missing."""
    quiz = await uow.quizzes.get(quiz_id, for_update=for_update)
    if quiz is None or (quiz.workspace_id, quiz.user_id) != (workspace_id, user_id):
        raise QuizNotFoundError()
    [progress] = await uow.quizzes.read_progress([quiz])
    return progress


def _hash_answer(answer: Answer) -> str:
    content = [sorted(set(answer.choice_ids)), answer.text]
    return hashlib.sha256(json.dumps(content).encode()).hexdigest()
