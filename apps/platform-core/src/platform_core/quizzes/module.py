"""Wires the module by hand."""

from collections.abc import Sequence
from dataclasses import dataclass

from fastapi import APIRouter
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from platform_core.billing.public import IQuizUsage
from platform_core.config import Settings
from platform_core.identity.public import IAccountDeletionStep
from platform_core.platform.background import BackgroundTask
from platform_core.platform.clock import Clock, utc_now
from platform_core.platform.http.errors import ErrorTable
from platform_core.platform.http.internal import InternalServiceGuard
from platform_core.platform.messaging.consumer import Subscription
from platform_core.quizzes.answering import RateFlashcard, SubmitAnswer
from platform_core.quizzes.creation import CreateQuiz, GetQuizOptions
from platform_core.quizzes.erasure import DeleteOldQuizzes, DeleteQuizzesOfAccount
from platform_core.quizzes.generation import FailQuiz, FinishOverdueTasks, GetWorkerInput, WorkerResults
from platform_core.quizzes.reading import DeleteQuiz, ReadQuizzes
from platform_core.quizzes.routes import QUIZ_ERRORS, create_internal_quizzes_router, create_quizzes_router
from platform_core.quizzes.unit_of_work import QuizzesUnitOfWork
from platform_core.quizzes.worker_requests import WorkerRequests
from platform_core.workspaces.public import IRetentionStep


@dataclass(frozen=True)
class QuizzesModule:
    router: APIRouter
    errors: ErrorTable
    background_tasks: Sequence[BackgroundTask]
    subscription: Subscription
    deletion_step: IAccountDeletionStep
    retention_step: IRetentionStep


def build_quizzes(
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    service_session_factory: async_sessionmaker[AsyncSession],
    usage: IQuizUsage,
    clock: Clock = utc_now,
) -> QuizzesModule:
    def unit_of_work() -> QuizzesUnitOfWork:
        return QuizzesUnitOfWork(session_factory)

    def service_unit_of_work() -> QuizzesUnitOfWork:
        return QuizzesUnitOfWork(service_session_factory)

    queues = settings.rabbitmq
    requests = WorkerRequests(queues.quiz_writer_queue_name, queues.quiz_checker_queue_name)
    fail = FailQuiz(usage)
    join = QuizzesUnitOfWork.sharing

    public = create_quizzes_router(
        GetQuizOptions(unit_of_work, usage),
        CreateQuiz(unit_of_work, usage, requests, clock),
        ReadQuizzes(unit_of_work, clock),
        DeleteQuiz(unit_of_work),
        SubmitAnswer(unit_of_work, requests, clock),
        RateFlashcard(unit_of_work, clock),
        clock,
    )
    router = APIRouter()
    router.include_router(public, prefix="/api/v1")
    router.include_router(
        create_internal_quizzes_router(
            GetWorkerInput(service_unit_of_work), InternalServiceGuard(settings.internal_service_token)
        )
    )
    overdue = FinishOverdueTasks(service_unit_of_work, requests, fail, clock)
    return QuizzesModule(
        router=router,
        errors=QUIZ_ERRORS,
        background_tasks=(BackgroundTask("overdue quizzes", overdue, interval_seconds=30),),
        subscription=WorkerResults(join, fail, clock).subscription(queues.quiz_results_queue_name),
        deletion_step=DeleteQuizzesOfAccount(join, usage),
        retention_step=DeleteOldQuizzes(join, clock),
    )
