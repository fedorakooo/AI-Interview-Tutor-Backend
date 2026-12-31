from collections.abc import Callable
from datetime import UTC, datetime
from uuid import UUID

from platform_core.training.application.content import TemplateContent, check_evidence_fits
from platform_core.training.application.drafting import Drafting
from platform_core.training.application.generated_draft import build_content, clean_draft
from platform_core.training.application.interfaces import (
    DraftRequest,
    ITrainingUnitOfWork,
    TemplateDetails,
)
from platform_core.training.domain.errors import TemplateNotFoundError, TemplateVersionNotFoundError
from platform_core.training.domain.template import OrganizationTemplate, TemplateStatus, TemplateVersion
from platform_core.workspaces.public import Permission, is_allowed, require_access

type Template = OrganizationTemplate[TemplateContent]
type Version = TemplateVersion[TemplateContent]


class _UseCase:
    def __init__(self, unit_of_work: Callable[[], ITrainingUnitOfWork]) -> None:
        self._unit_of_work = unit_of_work


class ListTemplates(_UseCase):
    """A person without the right to edit sees only published templates out of the archive."""

    async def __call__(
        self, workspace_id: UUID, user_id: UUID, *, include_archived: bool = False
    ) -> list[TemplateDetails]:
        async with self._unit_of_work() as uow:
            visible = await _get_visible_statuses(workspace_id, user_id, uow)
            found = await uow.templates.find(workspace_id)
        if not include_archived:
            visible -= {TemplateStatus.ARCHIVED}
        return [item for item in found if item.template.status in visible]


class GetTemplate(_UseCase):
    async def __call__(self, workspace_id: UUID, user_id: UUID, template_id: UUID) -> TemplateDetails:
        async with self._unit_of_work() as uow:
            visible = await _get_visible_statuses(workspace_id, user_id, uow)
            template = await _get(workspace_id, template_id, uow)
            if template.status not in visible:
                raise TemplateNotFoundError()
            return await _add_latest_version(template, uow)


class GetDraft(_UseCase):
    async def __call__(self, workspace_id: UUID, user_id: UUID, template_id: UUID) -> Template:
        async with self._unit_of_work() as uow:
            await require_access(workspace_id, user_id, Permission.MANAGE_TEMPLATES, uow)
            template = await _get(workspace_id, template_id, uow)
        template.get_draft()
        return template


class GetTemplateVersion(_UseCase):
    async def __call__(self, workspace_id: UUID, user_id: UUID, template_id: UUID, number: int) -> Version:
        async with self._unit_of_work() as uow:
            await require_access(workspace_id, user_id, Permission.MANAGE_TEMPLATES, uow)
            version = await uow.templates.get_version(workspace_id, template_id, number)
        if version is None:
            raise TemplateVersionNotFoundError()
        return version


class CreateTemplate(_UseCase):
    async def __call__(self, workspace_id: UUID, user_id: UUID, content: TemplateContent) -> TemplateDetails:
        async with self._unit_of_work() as uow:
            await require_access(workspace_id, user_id, Permission.MANAGE_TEMPLATES, uow)
            check_evidence_fits(content.template)
            return await _create(workspace_id, user_id, content, uow, is_generated=False)


class CreateTemplateFromText:
    """Asks a model for a draft. A person must save it once before it can be published."""

    def __init__(self, unit_of_work: Callable[[], ITrainingUnitOfWork], drafting: Drafting) -> None:
        self._unit_of_work = unit_of_work
        self._drafting = drafting

    async def __call__(self, workspace_id: UUID, user_id: UUID, request: DraftRequest) -> TemplateDetails:
        async with self._unit_of_work() as uow:
            await require_access(workspace_id, user_id, Permission.MANAGE_TEMPLATES, uow)
            await self._drafting.count_attempt(user_id, uow)
        # The model answers slowly, so the connection goes back to the pool before the call.
        draft = await self._drafting.draft(workspace_id, request)
        content = build_content(
            clean_draft(draft),
            level=request.level,
            language=request.language,
            duration_minutes=request.duration_minutes,
        )
        async with self._unit_of_work() as uow:
            # The right could be lost during the call.
            await require_access(workspace_id, user_id, Permission.MANAGE_TEMPLATES, uow)
            return await _create(workspace_id, user_id, content, uow, is_generated=True)


class SaveDraft(_UseCase):
    async def __call__(
        self, workspace_id: UUID, user_id: UUID, template_id: UUID, content: TemplateContent
    ) -> Template:
        async with self._unit_of_work() as uow:
            await require_access(workspace_id, user_id, Permission.MANAGE_TEMPLATES, uow)
            template = await _get(workspace_id, template_id, uow, for_update=True)
            check_evidence_fits(content.template)
            template.save_draft(content, datetime.now(UTC))
            await uow.templates.save(template)
            _record(uow, "training.template_draft_saved", template, user_id)
        return template


class PublishTemplate(_UseCase):
    async def __call__(self, workspace_id: UUID, user_id: UUID, template_id: UUID) -> Version:
        async with self._unit_of_work() as uow:
            await require_access(workspace_id, user_id, Permission.MANAGE_TEMPLATES, uow)
            template = await _get(workspace_id, template_id, uow, for_update=True)
            version = template.publish(user_id, datetime.now(UTC))
            check_evidence_fits(version.content.template)
            await uow.templates.add_version(version)
            await uow.templates.save(template)
            _record(uow, "training.template_published", template, user_id, version=version.number)
        return version


class ArchiveTemplate(_UseCase):
    """A repeated request changes nothing."""

    async def __call__(self, workspace_id: UUID, user_id: UUID, template_id: UUID) -> TemplateDetails:
        async with self._unit_of_work() as uow:
            await require_access(workspace_id, user_id, Permission.MANAGE_TEMPLATES, uow)
            template = await _get(workspace_id, template_id, uow, for_update=True)
            if template.archive(datetime.now(UTC)):
                await uow.templates.save(template)
                _record(uow, "training.template_archived", template, user_id)
            return await _add_latest_version(template, uow)


async def _get_visible_statuses(workspace_id: UUID, user_id: UUID, uow: ITrainingUnitOfWork) -> set[TemplateStatus]:
    access = await require_access(workspace_id, user_id, Permission.VIEW, uow)
    if is_allowed(access.workspace.kind, access.role, Permission.MANAGE_TEMPLATES):
        return set(TemplateStatus)
    return {TemplateStatus.PUBLISHED}


async def _get(
    workspace_id: UUID, template_id: UUID, uow: ITrainingUnitOfWork, *, for_update: bool = False
) -> Template:
    template = await uow.templates.get(workspace_id, template_id, for_update=for_update)
    if template is None:
        raise TemplateNotFoundError()
    return template


async def _add_latest_version(template: Template, uow: ITrainingUnitOfWork) -> TemplateDetails:
    number = template.latest_version
    current = await uow.templates.get_version(template.workspace_id, template.id, number) if number else None
    return TemplateDetails(template, current)


async def _create(
    workspace_id: UUID, user_id: UUID, content: TemplateContent, uow: ITrainingUnitOfWork, *, is_generated: bool
) -> TemplateDetails:
    now = datetime.now(UTC)
    template = OrganizationTemplate(
        workspace_id=workspace_id,
        created_by=user_id,
        created_at=now,
        updated_at=now,
        draft=content,
        draft_needs_review=is_generated,
    )
    await uow.templates.add(template)
    _record(uow, "training.template_created", template, user_id, is_generated=is_generated)
    return TemplateDetails(template, None)


def _record(uow: ITrainingUnitOfWork, action: str, template: Template, user_id: UUID, **details: int) -> None:
    uow.audit.record(
        action,
        actor_user_id=user_id,
        target_type="training_template",
        target_id=template.id,
        workspace_id=template.workspace_id,
        details=details,
    )
