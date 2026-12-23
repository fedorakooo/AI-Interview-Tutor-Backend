"""Wires the module by hand."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timedelta

import httpx
from ai_providers import AiModels, AiProviderSettings
from fastapi import APIRouter
from jwt_handler.handlers import InterviewSessionTokenIssuer
from shared_models.interview import INTERVIEW_SESSION_AUDIENCE
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from platform_core.billing.public import IInterviewUsage
from platform_core.config import Settings
from platform_core.identity.public import IAccountDeletionStep
from platform_core.platform.background import BackgroundTask
from platform_core.platform.clock import Clock, utc_now
from platform_core.platform.http.errors import ErrorTable
from platform_core.platform.http.internal import InternalServiceGuard
from platform_core.platform.messaging.consumer import Subscription
from platform_core.training.adapters.catalogue_files import read_catalogue
from platform_core.training.adapters.runtime_erasure import RuntimeData
from platform_core.training.adapters.template_drafter import AiTemplateDrafter, AiTopicWriter
from platform_core.training.adapters.unit_of_work import TrainingUnitOfWork
from platform_core.training.api.draft_routes import create_interview_drafts_router
from platform_core.training.api.errors import TRAINING_ERRORS
from platform_core.training.api.routes import create_catalogue_router, create_templates_router
from platform_core.training.api.session_routes import create_internal_sessions_router, create_sessions_router
from platform_core.training.application.catalogue import ListCatalogue, LoadCatalogue
from platform_core.training.application.drafting import Drafting, DraftLimit
from platform_core.training.application.erasure import (
    DeleteInterview,
    DeleteOldSessions,
    EraseRuntimeData,
    EraseSessionsOfAccount,
    LimitSessionsOfFormerMember,
)
from platform_core.training.application.interfaces import IInterviewDrafts, IInterviewSessions
from platform_core.training.application.interview_drafts import DeleteOldDrafts, DraftChosenTopics, DraftInterview
from platform_core.training.application.session_events import SessionEvents
from platform_core.training.application.sessions import (
    ExpireSessions,
    GetSessionContext,
    InterviewSessions,
    IssueConnectionToken,
    StartSession,
)
from platform_core.training.application.templates import (
    ArchiveTemplate,
    CreateTemplate,
    CreateTemplateFromText,
    GetDraft,
    GetTemplate,
    GetTemplateVersion,
    ListTemplates,
    PublishTemplate,
    SaveDraft,
)
from platform_core.workspaces.public import IRetentionStep, IWorkspaceStep


@dataclass(frozen=True)
class TrainingModule:
    router: APIRouter
    errors: ErrorTable
    background_tasks: Sequence[BackgroundTask]
    subscription: Subscription
    sessions: IInterviewSessions
    interview_drafts: IInterviewDrafts
    deletion_step: IAccountDeletionStep
    workspace_step: IWorkspaceStep
    retention_step: IRetentionStep


def build_training(
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    service_session_factory: async_sessionmaker[AsyncSession],
    usage: IInterviewUsage,
    runtime: httpx.AsyncClient,
    clock: Clock = utc_now,
) -> TrainingModule:
    """A session is protected by its workspace, so the work without one uses ``service_session_factory``.

    ``runtime`` is a client of the internal API of Interview Runtime. The caller closes it.
    """

    def unit_of_work() -> TrainingUnitOfWork:
        return TrainingUnitOfWork(session_factory)

    def service_unit_of_work() -> TrainingUnitOfWork:
        return TrainingUnitOfWork(service_session_factory)

    # A missing key does not stop Core. It only switches off the drafts from text.
    models = AiModels(settings.training.draft_models, AiProviderSettings())
    drafter = AiTemplateDrafter(models, settings.training.draft_timeout_seconds)
    limit = DraftLimit(settings.training.draft_limit, timedelta(minutes=settings.training.draft_limit_minutes))
    drafting = Drafting(unit_of_work, drafter, usage, limit, clock)
    draft_lifetime = timedelta(minutes=settings.training.interview_draft_lifetime_minutes)

    sessions = InterviewSessions(TrainingUnitOfWork.sharing, usage, clock)
    issuer = InterviewSessionTokenIssuer(settings.jwt.private_key.get_secret_value(), INTERVIEW_SESSION_AUDIENCE)

    public = APIRouter(prefix="/api/v1")
    public.include_router(create_catalogue_router(ListCatalogue(unit_of_work)))
    public.include_router(
        create_templates_router(
            list_templates=ListTemplates(unit_of_work),
            get_template=GetTemplate(unit_of_work),
            get_draft=GetDraft(unit_of_work),
            get_version=GetTemplateVersion(unit_of_work),
            create_template=CreateTemplate(unit_of_work),
            create_from_text=CreateTemplateFromText(unit_of_work, drafting),
            save_draft=SaveDraft(unit_of_work),
            publish_template=PublishTemplate(unit_of_work),
            archive_template=ArchiveTemplate(unit_of_work),
        )
    )
    start_session = StartSession(unit_of_work, sessions)
    public.include_router(
        create_sessions_router(
            start_session,
            IssueConnectionToken(unit_of_work, issuer, clock),
            DeleteInterview(unit_of_work, clock),
        )
    )
    draft_interview = DraftInterview(unit_of_work, drafting, usage, draft_lifetime, clock)
    public.include_router(create_interview_drafts_router(draft_interview, start_session))
    router = APIRouter()
    router.include_router(public)
    router.include_router(
        create_internal_sessions_router(
            GetSessionContext(service_unit_of_work), InternalServiceGuard(settings.internal_service_token)
        )
    )
    load_catalogue = LoadCatalogue(unit_of_work, read_catalogue)
    return TrainingModule(
        router=router,
        errors=TRAINING_ERRORS,
        background_tasks=(
            BackgroundTask("training catalogue", load_catalogue, interval_seconds=3600),
            BackgroundTask(
                "overdue interview sessions", ExpireSessions(service_unit_of_work, usage, clock), interval_seconds=30
            ),
            BackgroundTask(
                "old interview drafts", DeleteOldDrafts(service_unit_of_work, limit.period, clock), interval_seconds=600
            ),
            BackgroundTask(
                "interview data erasure",
                EraseRuntimeData(service_unit_of_work, RuntimeData(runtime), clock),
                interval_seconds=5,
            ),
        ),
        subscription=SessionEvents(TrainingUnitOfWork.sharing, usage).subscription(
            settings.rabbitmq.interview_events_queue_name
        ),
        sessions=sessions,
        interview_drafts=DraftChosenTopics(
            unit_of_work,
            drafting,
            AiTopicWriter(models, settings.training.draft_timeout_seconds),
            usage,
            draft_lifetime,
            clock,
        ),
        deletion_step=EraseSessionsOfAccount(TrainingUnitOfWork.sharing, clock),
        workspace_step=LimitSessionsOfFormerMember(TrainingUnitOfWork.sharing, clock),
        retention_step=DeleteOldSessions(TrainingUnitOfWork.sharing, clock),
    )
