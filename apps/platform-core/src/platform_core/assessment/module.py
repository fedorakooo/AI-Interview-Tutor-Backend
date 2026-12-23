"""Wires the module by hand."""

from collections.abc import Sequence
from dataclasses import dataclass

import httpx
from fastapi import APIRouter
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from platform_core.assessment.adapters.interview_results import RuntimeInterviewResults
from platform_core.assessment.adapters.unit_of_work import AssessmentUnitOfWork
from platform_core.assessment.api.admin_routes import create_feedback_admin_router
from platform_core.assessment.api.errors import ASSESSMENT_ERRORS
from platform_core.assessment.api.history_routes import create_history_router
from platform_core.assessment.api.internal_routes import create_internal_reports_router
from platform_core.assessment.api.progress_routes import create_progress_router
from platform_core.assessment.api.routes import create_feedback_router
from platform_core.assessment.application.collection import CollectResults, FinishedInterviews, TextRequests
from platform_core.assessment.application.erasure import EraseExpiredTexts, EraseReportsOfAccount
from platform_core.assessment.application.feedback import LeaveFeedback, ListFeedback, OpenTranscript
from platform_core.assessment.application.history import (
    GetInterview,
    GetOwnFeedback,
    GetOwnTranscript,
    GetReport,
    ListInterviews,
)
from platform_core.assessment.application.interfaces import IInterviewResults, IPersonalWords, IReportNotifier
from platform_core.assessment.application.personal_words import PersonalWords
from platform_core.assessment.application.progress import GetTrainingProgress
from platform_core.assessment.application.texts import FinishOverdueTexts, FinishReport, GetTextsInput, TextResults
from platform_core.config import Settings
from platform_core.identity.public import IAccountDeletionStep
from platform_core.platform.background import BackgroundTask
from platform_core.platform.clock import Clock, utc_now
from platform_core.platform.http.errors import ErrorTable
from platform_core.platform.http.internal import InternalServiceGuard
from platform_core.platform.messaging.consumer import Subscription


@dataclass(frozen=True)
class AssessmentModule:
    router: APIRouter
    errors: ErrorTable
    background_tasks: Sequence[BackgroundTask]
    subscriptions: Sequence[Subscription]
    deletion_step: IAccountDeletionStep
    personal_words: IPersonalWords
    interviews: IInterviewResults


def build_assessment(
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    service_session_factory: async_sessionmaker[AsyncSession],
    runtime: httpx.AsyncClient,
    notifier: IReportNotifier,
    clock: Clock = utc_now,
) -> AssessmentModule:
    """``runtime`` is a client of the internal API of Interview Runtime. The caller closes it.

    A report is protected by its workspace, so the background work, the internal API and the platform team use
    ``service_session_factory``.
    """

    def unit_of_work() -> AssessmentUnitOfWork:
        return AssessmentUnitOfWork(session_factory)

    def service_unit_of_work() -> AssessmentUnitOfWork:
        return AssessmentUnitOfWork(service_session_factory)

    interviews = RuntimeInterviewResults(runtime)
    requests = TextRequests(settings.rabbitmq.report_writer_queue_name)
    finish = FinishReport(notifier, clock)

    public = APIRouter(prefix="/api/v1")
    public.include_router(create_feedback_router(LeaveFeedback(unit_of_work, clock), GetOwnFeedback(unit_of_work)))
    public.include_router(
        create_history_router(
            ListInterviews(unit_of_work),
            GetInterview(unit_of_work),
            GetReport(unit_of_work),
            GetOwnTranscript(unit_of_work, interviews),
        )
    )
    public.include_router(create_progress_router(GetTrainingProgress(unit_of_work)))
    public.include_router(
        create_feedback_admin_router(
            ListFeedback(service_unit_of_work), OpenTranscript(service_unit_of_work, interviews)
        )
    )
    router = APIRouter()
    router.include_router(public)
    router.include_router(
        create_internal_reports_router(
            GetTextsInput(service_unit_of_work), InternalServiceGuard(settings.internal_service_token)
        )
    )
    return AssessmentModule(
        router=router,
        errors=ASSESSMENT_ERRORS,
        background_tasks=(
            BackgroundTask(
                "interview results",
                CollectResults(service_unit_of_work, interviews, requests, clock),
                interval_seconds=1,
            ),
            BackgroundTask(
                "overdue report texts",
                FinishOverdueTexts(service_unit_of_work, requests, finish, clock),
                interval_seconds=30,
            ),
            BackgroundTask(
                "texts of former members", EraseExpiredTexts(service_unit_of_work, clock), interval_seconds=600
            ),
        ),
        subscriptions=(
            FinishedInterviews(AssessmentUnitOfWork.sharing, clock).subscription(
                settings.rabbitmq.finished_interviews_queue_name
            ),
            TextResults(AssessmentUnitOfWork.sharing, finish).subscription(settings.rabbitmq.report_results_queue_name),
        ),
        deletion_step=EraseReportsOfAccount(AssessmentUnitOfWork.sharing, clock),
        personal_words=PersonalWords(service_unit_of_work, interviews),
        interviews=interviews,
    )
