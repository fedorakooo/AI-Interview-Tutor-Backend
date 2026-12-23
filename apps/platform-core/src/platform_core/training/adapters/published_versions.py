from uuid import UUID

from shared_models.interview import InterviewLanguage, InterviewLevel
from sqlalchemy import select

from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.training.adapters.models import TrainingTemplateORM, TrainingTemplateVersionORM
from platform_core.training.application.content import CatalogueTemplate, TemplateContent
from platform_core.training.application.interfaces import PublishedTemplateVersion
from platform_core.training.domain.errors import TemplateArchivedError, TemplateVersionNotFoundError


async def get_published_version(
    version_id: UUID,
    workspace_id: UUID,
    uow: SqlAlchemyUnitOfWork,
    *,
    level: InterviewLevel | None = None,
    language: InterviewLanguage | None = None,
    accept_archived: bool = False,
) -> PublishedTemplateVersion:
    """Read a version for a new interview in the transaction of the caller, who has checked the access before.

    A system template needs both choices (TemplateChoiceRequiredError). A template of an organization sets them itself
    and refuses other values (TemplateChoiceFixedError). A version of another workspace looks missing.
    ``accept_archived`` is for an interview that was promised before the template went to the archive.
    """
    found = (
        await uow.session.execute(
            select(TrainingTemplateORM, TrainingTemplateVersionORM)
            .join(TrainingTemplateVersionORM, TrainingTemplateVersionORM.template_id == TrainingTemplateORM.id)
            .where(TrainingTemplateVersionORM.id == version_id)
        )
    ).one_or_none()
    if found is None:
        raise TemplateVersionNotFoundError()
    template, version = found.tuple()
    is_system = template.workspace_id is None
    if not is_system and template.workspace_id != workspace_id:
        raise TemplateVersionNotFoundError()
    if template.archived_at is not None and not accept_archived:
        raise TemplateArchivedError()
    content = (CatalogueTemplate if is_system else TemplateContent).model_validate(version.content)
    snapshot = content.snapshot_for(level, language)
    return PublishedTemplateVersion(
        id=version.id,
        template_id=template.id,
        number=version.number,
        title=content.title_in(snapshot.language),
        is_system=is_system,
        snapshot=snapshot,
    )
