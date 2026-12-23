from uuid import uuid5

from shared_models.messaging.quiz_events import QuizAnswerCheckRequested, QuizRequested

from platform_core.quizzes.entities import Attempt, Quiz
from platform_core.quizzes.interfaces import IQuizzesUnitOfWork


class WorkerRequests:
    """Sends the tasks to AI Processing Worker. The outbox drops a repeated id, so every request has its own one."""

    def __init__(self, writer_queue: str, checker_queue: str) -> None:
        self._writer_queue = writer_queue
        self._checker_queue = checker_queue

    async def write(self, quiz: Quiz, uow: IQuizzesUnitOfWork) -> None:
        message_id = uuid5(quiz.id, f"quiz:{quiz.task.requests}")
        await uow.outbox.add_task(self._writer_queue, QuizRequested(quiz_id=quiz.id), message_id)

    async def check(self, attempt: Attempt, uow: IQuizzesUnitOfWork) -> None:
        message_id = uuid5(attempt.id, f"answer:{attempt.task.requests}")
        await uow.outbox.add_task(self._checker_queue, QuizAnswerCheckRequested(attempt_id=attempt.id), message_id)
