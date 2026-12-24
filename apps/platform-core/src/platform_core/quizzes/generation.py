"""The work of AI Processing Worker as Core sees it: the inputs, the results and the lost tasks."""

import logging
from collections.abc import Callable
from datetime import timedelta
from typing import Final
from uuid import UUID

from contracts.messaging.envelope import EventEnvelope
from contracts.messaging.quiz_events import (
    QuizAnswerChecked,
    QuizAnswerCheckedPayload,
    QuizAnswerCheckFailed,
    QuizAnswerCheckFailedPayload,
    QuizAnswerInput,
    QuizGenerated,
    QuizGeneratedPayload,
    QuizGenerationFailed,
    QuizGenerationFailedPayload,
    QuizInput,
)

from platform_core.billing.public import IQuizUsage
from platform_core.platform.clock import Clock
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.platform.messaging.consumer import EventHandler, Subscription
from platform_core.quizzes.content import build_questions
from platform_core.quizzes.entities import AttemptStatus, Quiz, QuizFailure, QuizStatus
from platform_core.quizzes.errors import MalformedQuizError, QuizNotFoundError
from platform_core.quizzes.grading import grade_open_answer
from platform_core.quizzes.interfaces import IQuizzesUnitOfWork
from platform_core.quizzes.worker_requests import WorkerRequests

logger = logging.getLogger(__name__)

# The results quote a person, so no queue keeps them longer.
RESULT_LIFETIME: Final = timedelta(days=7)

type JoinQuizzes = Callable[[SqlAlchemyUnitOfWork], IQuizzesUnitOfWork]


class GetWorkerInput:
    """Both methods raise QuizNotFoundError when nobody waits for the result any more."""

    def __init__(self, unit_of_work: Callable[[], IQuizzesUnitOfWork]) -> None:
        self._unit_of_work = unit_of_work

    async def of_quiz(self, quiz_id: UUID) -> QuizInput:
        async with self._unit_of_work() as uow:
            quiz = await uow.quizzes.get(quiz_id)
        if quiz is None or quiz.status != QuizStatus.GENERATING:
            raise QuizNotFoundError()
        return QuizInput(
            quiz_id=quiz.id,
            workspace_id=quiz.workspace_id,
            topic=quiz.topic.title,
            level=quiz.level,
            language=quiz.language,
            question_count=quiz.question_count,
        )

    async def of_answer(self, attempt_id: UUID) -> QuizAnswerInput:
        async with self._unit_of_work() as uow:
            attempt = await uow.attempts.get(attempt_id)
            if attempt is None or attempt.status != AttemptStatus.CHECKING:
                raise QuizNotFoundError()
            quiz = await uow.quizzes.get(attempt.quiz_id)
            if quiz is None:
                raise QuizNotFoundError()
            [progress] = await uow.quizzes.read_progress([quiz])
        question = next(item.question for item in progress.questions if item.question.id == attempt.question_id)
        assert question.reference_answer is not None and attempt.answer.text is not None
        return QuizAnswerInput(
            attempt_id=attempt.id,
            workspace_id=quiz.workspace_id,
            language=quiz.language,
            question=question.prompt,
            reference_answer=question.reference_answer,
            rubric=list(question.rubric),
            answer=attempt.answer.text,
        )


class FailQuiz:
    """Ends a quiz that nobody will see and returns its use. Only a quiz in work can fail, so the use returns once."""

    def __init__(self, usage: IQuizUsage) -> None:
        self._usage = usage

    async def __call__(self, quiz: Quiz, failure: QuizFailure, uow: IQuizzesUnitOfWork) -> None:
        assert quiz.status == QuizStatus.GENERATING
        quiz.finish(QuizStatus.FAILED, failure)
        await uow.quizzes.save(quiz)
        await self._usage.give_back(quiz.id, uow)


class WorkerResults:
    """The results come more than once, in any order and also after Core has stopped waiting."""

    def __init__(self, join: JoinQuizzes, fail: FailQuiz, clock: Clock) -> None:
        self._join = join
        self._fail = fail
        self._clock = clock

    def subscription(self, queue: str) -> Subscription:
        return Subscription(
            queue,
            (
                EventHandler("quiz.generated", QuizGenerated, self.record_quiz),
                EventHandler("quiz.generation_failed", QuizGenerationFailed, self.record_quiz_failure),
                EventHandler("quiz_answer.checked", QuizAnswerChecked, self.record_check),
                EventHandler("quiz_answer.check_failed", QuizAnswerCheckFailed, self.record_check_failure),
            ),
            message_ttl=RESULT_LIFETIME,
        )

    async def record_quiz(self, event: EventEnvelope[QuizGeneratedPayload], uow: SqlAlchemyUnitOfWork) -> None:
        own, payload = self._join(uow), event.payload
        quiz = await own.quizzes.get(payload.quiz_id, for_update=True)
        if quiz is None or quiz.status != QuizStatus.GENERATING:
            return
        quiz.prompt_version, quiz.model = payload.prompt_version, payload.model
        try:
            questions = build_questions(quiz.id, payload.questions, quiz.question_count)
        except MalformedQuizError as error:
            logger.warning("Quiz is refused quiz_id=%s reason=%s model=%s", quiz.id, error, payload.model)
            await self._fail(quiz, QuizFailure.MALFORMED, own)
            return
        await own.quizzes.add_questions(questions)
        quiz.finish(QuizStatus.READY)
        await own.quizzes.save(quiz)
        logger.info("Quiz is ready quiz_id=%s", quiz.id)

    async def record_quiz_failure(
        self, event: EventEnvelope[QuizGenerationFailedPayload], uow: SqlAlchemyUnitOfWork
    ) -> None:
        own, payload = self._join(uow), event.payload
        quiz = await own.quizzes.get(payload.quiz_id, for_update=True)
        if quiz is None or quiz.status != QuizStatus.GENERATING:
            return
        logger.warning("Quiz failed quiz_id=%s error_code=%s", quiz.id, payload.error_code)
        await self._fail(quiz, QuizFailure.UNAVAILABLE, own)

    async def record_check(self, event: EventEnvelope[QuizAnswerCheckedPayload], uow: SqlAlchemyUnitOfWork) -> None:
        own, payload = self._join(uow), event.payload
        attempt = await own.attempts.get(payload.attempt_id, for_update=True)
        if attempt is None or attempt.status != AttemptStatus.CHECKING or attempt.answer.text is None:
            return
        quiz = await own.quizzes.get(attempt.quiz_id)
        assert quiz is not None
        [progress] = await own.quizzes.read_progress([quiz])
        question = next(item.question for item in progress.questions if item.question.id == attempt.question_id)
        grade = grade_open_answer(
            question, attempt.answer.text, payload.covered, payload.false_statements, payload.feedback
        )
        if len(grade.covered_points) < len({item.point for item in payload.covered}):
            logger.warning(
                "Points without a quote of their own are not counted attempt_id=%s model=%s", attempt.id, payload.model
            )
        attempt.finish(self._clock(), grade)
        await own.attempts.save(attempt)

    async def record_check_failure(
        self, event: EventEnvelope[QuizAnswerCheckFailedPayload], uow: SqlAlchemyUnitOfWork
    ) -> None:
        own, payload = self._join(uow), event.payload
        attempt = await own.attempts.get(payload.attempt_id, for_update=True)
        if attempt is None or attempt.status != AttemptStatus.CHECKING:
            return
        logger.warning("Quiz answer is not checked attempt_id=%s error_code=%s", attempt.id, payload.error_code)
        attempt.finish(self._clock(), None)
        await own.attempts.save(attempt)


class FinishOverdueTasks:
    """A step of a background task. It repeats a lost task once and then gives up."""

    def __init__(
        self, unit_of_work: Callable[[], IQuizzesUnitOfWork], requests: WorkerRequests, fail: FailQuiz, clock: Clock
    ) -> None:
        self._unit_of_work = unit_of_work
        self._requests = requests
        self._fail = fail
        self._clock = clock

    async def __call__(self) -> bool:
        has_quiz = await self._finish_quiz()
        return await self._finish_attempt() or has_quiz

    async def _finish_quiz(self) -> bool:
        now = self._clock()
        async with self._unit_of_work() as uow:
            quiz = await uow.quizzes.take_overdue(now)
            if quiz is None:
                return False
            logger.warning("Quiz is overdue quiz_id=%s requests=%s", quiz.id, quiz.task.requests)
            if quiz.task.request(now):
                await uow.quizzes.save(quiz)
                await self._requests.write(quiz, uow)
            else:
                await self._fail(quiz, QuizFailure.UNAVAILABLE, uow)
        return True

    async def _finish_attempt(self) -> bool:
        now = self._clock()
        async with self._unit_of_work() as uow:
            attempt = await uow.attempts.take_overdue(now)
            if attempt is None:
                return False
            logger.warning("Quiz answer is overdue attempt_id=%s requests=%s", attempt.id, attempt.task.requests)
            if attempt.task.request(now):
                await self._requests.check(attempt, uow)
            else:
                attempt.finish(now, None)
            await uow.attempts.save(attempt)
        return True
