"""Wires the module by hand."""

from collections.abc import Sequence
from dataclasses import dataclass

from ai_providers import AiModels, AiProviderSettings
from fastapi import APIRouter
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from platform_core.config import TrainingSettings
from platform_core.platform.background import BackgroundTask
from platform_core.platform.http.errors import ErrorTable
from platform_core.training.adapters.catalogue_files import read_catalogue
from platform_core.training.adapters.template_drafter import AiTemplateDrafter
from platform_core.training.adapters.unit_of_work import TrainingUnitOfWork
from platform_core.training.api.errors import TRAINING_ERRORS
from platform_core.training.api.routes import create_catalogue_router, create_templates_router
from platform_core.training.application.catalogue import ListCatalogue, LoadCatalogue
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


@dataclass(frozen=True)
class TrainingModule:
    router: APIRouter
    errors: ErrorTable
    background_tasks: Sequence[BackgroundTask]


def build_training(settings: TrainingSettings, session_factory: async_sessionmaker[AsyncSession]) -> TrainingModule:
    def unit_of_work() -> TrainingUnitOfWork:
        return TrainingUnitOfWork(session_factory)

    # A missing key does not stop Core. It only switches off the drafts from text.
    models = AiModels(settings.draft_models, AiProviderSettings())
    drafter = AiTemplateDrafter(models, settings.draft_timeout_seconds)

    router = APIRouter(prefix="/api/v1")
    router.include_router(create_catalogue_router(ListCatalogue(unit_of_work)))
    router.include_router(
        create_templates_router(
            list_templates=ListTemplates(unit_of_work),
            get_template=GetTemplate(unit_of_work),
            get_draft=GetDraft(unit_of_work),
            get_version=GetTemplateVersion(unit_of_work),
            create_template=CreateTemplate(unit_of_work),
            create_from_text=CreateTemplateFromText(unit_of_work, drafter),
            save_draft=SaveDraft(unit_of_work),
            publish_template=PublishTemplate(unit_of_work),
            archive_template=ArchiveTemplate(unit_of_work),
        )
    )
    load_catalogue = LoadCatalogue(unit_of_work, read_catalogue)
    return TrainingModule(
        router=router,
        errors=TRAINING_ERRORS,
        background_tasks=(BackgroundTask("training catalogue", load_catalogue, interval_seconds=3600),),
    )
