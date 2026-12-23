"""Wires the module by hand."""

from collections.abc import Sequence
from dataclasses import dataclass

from fastapi import APIRouter
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from platform_core.assessment.public import IInterviewResults
from platform_core.candidate_profile.public import ICvStorage
from platform_core.data_export.contents import PersonalData
from platform_core.data_export.errors import EXPORT_ERRORS
from platform_core.data_export.repository import DataExportUnitOfWork
from platform_core.data_export.routes import create_data_export_router
from platform_core.data_export.use_cases import (
    BuildExports,
    CreateExportLink,
    DeleteExpiredExports,
    DeleteExportOfAccount,
    DownloadExport,
    GetExport,
    RequestExport,
)
from platform_core.identity.public import IAccountDeletionStep
from platform_core.platform.background import BackgroundTask
from platform_core.platform.clock import Clock, utc_now
from platform_core.platform.http.errors import ErrorTable


@dataclass(frozen=True)
class DataExportModule:
    router: APIRouter
    errors: ErrorTable
    background_tasks: Sequence[BackgroundTask]
    deletion_step: IAccountDeletionStep


def build_data_export(
    session_factory: async_sessionmaker[AsyncSession],
    service_session_factory: async_sessionmaker[AsyncSession],
    interviews: IInterviewResults,
    storage: ICvStorage,
    clock: Clock = utc_now,
) -> DataExportModule:
    """The background work reads a personal workspace without its owner, so it uses ``service_session_factory``."""

    def unit_of_work() -> DataExportUnitOfWork:
        return DataExportUnitOfWork(session_factory)

    def service_unit_of_work() -> DataExportUnitOfWork:
        return DataExportUnitOfWork(service_session_factory)

    personal_data = PersonalData(service_unit_of_work, interviews, storage, clock)
    return DataExportModule(
        router=create_data_export_router(
            RequestExport(unit_of_work, clock),
            GetExport(unit_of_work),
            CreateExportLink(unit_of_work, clock),
            DownloadExport(unit_of_work, storage, clock),
            prefix="/api/v1",
        ),
        errors=EXPORT_ERRORS,
        background_tasks=(
            BackgroundTask(
                "data exports", BuildExports(service_unit_of_work, personal_data, storage, clock), interval_seconds=5
            ),
            BackgroundTask(
                "expired data exports", DeleteExpiredExports(service_unit_of_work, clock), interval_seconds=60
            ),
        ),
        deletion_step=DeleteExportOfAccount(DataExportUnitOfWork.sharing),
    )
