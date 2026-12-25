import logging
from abc import abstractmethod
from collections.abc import Sequence
from uuid import UUID

from ai_providers import ModelCall
from contracts.messaging import (
    EventEnvelope,
    QuizAnswerChecked,
    QuizAnswerCheckedPayload,
    QuizAnswerCheckFailed,
    QuizAnswerCheckFailedPayload,
    QuizAnswerCheckRequested,
    QuizGenerated,
    QuizGeneratedPayload,
    QuizGenerationFailed,
    QuizGenerationFailedPayload,
    QuizRequested,
)
from pydantic import BaseModel

from src.application.errors import TaskGoneError, WritingError
from src.application.interfaces import IAnswerChecker, IEventPublisher, IQuizSource, IQuizWriter, ITaskHandler
from src.application.usage import publish_usage

logger = logging.getLogger(__name__)


class QuizTask[TaskT: BaseModel](ITaskHandler[TaskT]):
    """The common order of the tasks of the quizzes. A subclass says what is asked and how the result is called."""

    def __init__(self, publisher: IEventPublisher) -> None:
        self._publisher = publisher

    async def __call__(self, task: TaskT, *, is_last_attempt: bool) -> None:
        try:
            result = await self._run(task)
        except TaskGoneError:
            logger.info("Nobody needs the result of the task task=%s", task)
            return
        except Exception as error:
            is_final = isinstance(error, WritingError) and not error.retryable
            if is_final or is_last_attempt:
                code = error.code if isinstance(error, WritingError) else "QUIZ_ERROR"
                await self._publisher.publish(self._to_failure(task, code))
                logger.warning("Quiz task failed task=%s code=%s", task, code)
            if is_final:
                return
            raise
        # Outside of the try block: a broker failure is not a failure of the model.
        await self._publisher.publish(result)
        logger.info("Quiz task is done task=%s", task)

    @abstractmethod
    async def _run(self, task: TaskT) -> EventEnvelope: ...

    @abstractmethod
    def _to_failure(self, task: TaskT, code: str) -> EventEnvelope: ...

    async def _publish_usage(self, calls: Sequence[ModelCall], workspace_id: UUID, operation_id: UUID) -> None:
        await publish_usage(
            self._publisher, calls, workspace_id=workspace_id, correlation_id=operation_id, session_id=None
        )


class WriteQuiz(QuizTask[QuizRequested]):
    def __init__(self, source: IQuizSource, writer: IQuizWriter, publisher: IEventPublisher) -> None:
        super().__init__(publisher)
        self._source = source
        self._writer = writer

    async def _run(self, task: QuizRequested) -> EventEnvelope:
        given = await self._source.get_quiz(task.quiz_id)
        try:
            written = await self._writer.write(given)
        except WritingError as error:
            await self._publish_usage(error.calls, given.workspace_id, given.quiz_id)
            raise
        await self._publish_usage(written.calls, given.workspace_id, given.quiz_id)
        payload = QuizGeneratedPayload(
            quiz_id=given.quiz_id,
            questions=written.questions,
            prompt_version=written.prompt_version,
            model=written.model,
        )
        return QuizGenerated(correlation_id=given.quiz_id, workspace_id=given.workspace_id, payload=payload)

    def _to_failure(self, task: QuizRequested, code: str) -> EventEnvelope:
        payload = QuizGenerationFailedPayload(quiz_id=task.quiz_id, error_code=code)
        return QuizGenerationFailed(correlation_id=task.quiz_id, payload=payload)


class CheckQuizAnswer(QuizTask[QuizAnswerCheckRequested]):
    def __init__(self, source: IQuizSource, checker: IAnswerChecker, publisher: IEventPublisher) -> None:
        super().__init__(publisher)
        self._source = source
        self._checker = checker

    async def _run(self, task: QuizAnswerCheckRequested) -> EventEnvelope:
        given = await self._source.get_answer(task.attempt_id)
        try:
            checked = await self._checker.check(given)
        except WritingError as error:
            await self._publish_usage(error.calls, given.workspace_id, given.attempt_id)
            raise
        await self._publish_usage(checked.calls, given.workspace_id, given.attempt_id)
        payload = QuizAnswerCheckedPayload(
            attempt_id=given.attempt_id,
            covered=checked.covered,
            false_statements=checked.false_statements,
            feedback=checked.feedback,
            prompt_version=checked.prompt_version,
            model=checked.model,
        )
        return QuizAnswerChecked(correlation_id=given.attempt_id, workspace_id=given.workspace_id, payload=payload)

    def _to_failure(self, task: QuizAnswerCheckRequested, code: str) -> EventEnvelope:
        payload = QuizAnswerCheckFailedPayload(attempt_id=task.attempt_id, error_code=code)
        return QuizAnswerCheckFailed(correlation_id=task.attempt_id, payload=payload)
