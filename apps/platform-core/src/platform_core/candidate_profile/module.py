"""Wires the module by hand."""

from collections.abc import Sequence
from dataclasses import dataclass

from fastapi import APIRouter
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from platform_core.candidate_profile.analysis.internal_routes import create_internal_cv_router
from platform_core.candidate_profile.analysis.overdue import RepeatOverdueAnalyses
from platform_core.candidate_profile.analysis.results import create_results_subscription
from platform_core.candidate_profile.deletion.files import DeleteCvFiles, DeleteOrphanCvFiles
from platform_core.candidate_profile.deletion.steps import DeleteCvsOfAccount, DeleteCvsOfFormerMember, DeleteOldCvs
from platform_core.candidate_profile.documents.legacy_routes import create_legacy_cv_router
from platform_core.candidate_profile.documents.routes import create_cvs_router
from platform_core.candidate_profile.documents.use_cases import AnalysisRequests, DeleteCv, GetCv, ListCvs, UploadCv
from platform_core.candidate_profile.errors import CV_ERRORS
from platform_core.candidate_profile.interfaces import ICvStorage
from platform_core.candidate_profile.storage import S3CvStorage
from platform_core.candidate_profile.unit_of_work import CandidateProfileUnitOfWork
from platform_core.config import Settings
from platform_core.identity.public import IAccountDeletionStep
from platform_core.platform.background import BackgroundTask
from platform_core.platform.http.errors import ErrorTable
from platform_core.platform.http.internal import InternalServiceGuard
from platform_core.platform.messaging.consumer import Subscription
from platform_core.workspaces.public import IRetentionStep, IWorkspaceStep


@dataclass(frozen=True)
class CandidateProfileModule:
    router: APIRouter
    errors: ErrorTable
    subscription: Subscription
    background_tasks: Sequence[BackgroundTask]
    workspace_step: IWorkspaceStep
    deletion_step: IAccountDeletionStep
    retention_step: IRetentionStep
    storage: ICvStorage


def build_candidate_profile(
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    service_session_factory: async_sessionmaker[AsyncSession],
) -> CandidateProfileModule:
    """A CV is protected by its workspace, so the work without one uses ``service_session_factory``."""

    def unit_of_work() -> CandidateProfileUnitOfWork:
        return CandidateProfileUnitOfWork(session_factory)

    def service_unit_of_work() -> CandidateProfileUnitOfWork:
        return CandidateProfileUnitOfWork(service_session_factory)

    storage = S3CvStorage(settings.s3)
    requests = AnalysisRequests(settings.rabbitmq.cv_analyzer_queue_name)
    upload_cv = UploadCv(unit_of_work, storage, requests)
    list_cvs = ListCvs(unit_of_work)

    public = APIRouter(prefix="/api/v1")
    public.include_router(create_cvs_router(upload_cv, list_cvs, GetCv(unit_of_work), DeleteCv(unit_of_work)))
    public.include_router(create_legacy_cv_router(upload_cv, list_cvs))
    router = APIRouter()
    router.include_router(public)
    router.include_router(
        create_internal_cv_router(service_unit_of_work, InternalServiceGuard(settings.internal_service_token))
    )
    return CandidateProfileModule(
        router=router,
        errors=CV_ERRORS,
        subscription=create_results_subscription(settings.rabbitmq.cv_results_queue_name),
        background_tasks=(
            BackgroundTask(
                "overdue CV analyses", RepeatOverdueAnalyses(service_unit_of_work, requests), interval_seconds=60
            ),
            BackgroundTask("CV file deletion", DeleteCvFiles(service_unit_of_work, storage), interval_seconds=5),
            BackgroundTask(
                "CV file cleanup", DeleteOrphanCvFiles(service_unit_of_work, storage), interval_seconds=3600
            ),
        ),
        workspace_step=DeleteCvsOfFormerMember(),
        deletion_step=DeleteCvsOfAccount(),
        retention_step=DeleteOldCvs(),
        storage=storage,
    )
