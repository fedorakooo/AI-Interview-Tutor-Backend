from typing import Any
from uuid import UUID

from fastapi import APIRouter
from shared_models.interview import InterviewLanguage

from platform_core.identity.public import CurrentUser
from platform_core.training.api.schemas import (
    CatalogueTemplateResponse,
    DraftResponse,
    TemplateFromTextRequest,
    TemplateResponse,
    VersionResponse,
)
from platform_core.training.application.catalogue import ListCatalogue
from platform_core.training.application.content import TemplateContent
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
from platform_core.workspaces.public import ACCESS_RESPONSES

ARCHIVED: dict[int | str, dict[str, Any]] = {
    409: {"description": "The template is in the archive (TRAINING_TEMPLATE_ARCHIVED)"}
}


def create_catalogue_router(list_catalogue: ListCatalogue) -> APIRouter:
    router = APIRouter(prefix="/workspaces/{workspace_id}/training-catalogue", tags=["Training templates"])

    @router.get("", responses=ACCESS_RESPONSES)
    async def get_catalogue(
        workspace_id: UUID, user: CurrentUser, language: InterviewLanguage = InterviewLanguage.EN
    ) -> list[CatalogueTemplateResponse]:
        """Show the system templates. ``language`` is only the language of this answer."""
        found = await list_catalogue(workspace_id, user.user_id)
        return [CatalogueTemplateResponse.from_entry(item, language) for item in found]

    return router


def create_templates_router(
    *,
    list_templates: ListTemplates,
    get_template: GetTemplate,
    get_draft: GetDraft,
    get_version: GetTemplateVersion,
    create_template: CreateTemplate,
    create_from_text: CreateTemplateFromText,
    save_draft: SaveDraft,
    publish_template: PublishTemplate,
    archive_template: ArchiveTemplate,
) -> APIRouter:
    """The owner and the admins of an organization edit its templates. The other members see the published ones."""
    router = APIRouter(prefix="/workspaces/{workspace_id}/training-templates", tags=["Training templates"])

    @router.get("", responses=ACCESS_RESPONSES)
    async def get_templates(
        workspace_id: UUID, user: CurrentUser, include_archived: bool = False
    ) -> list[TemplateResponse]:
        """``include_archived`` works only for those who may edit."""
        found = await list_templates(workspace_id, user.user_id, include_archived=include_archived)
        return [TemplateResponse.from_details(item) for item in found]

    @router.post("", status_code=201, responses=ACCESS_RESPONSES)
    async def create(workspace_id: UUID, user: CurrentUser, body: TemplateContent) -> TemplateResponse:
        """Create a template with a draft. Nobody can use it before the publication."""
        return TemplateResponse.from_details(await create_template(workspace_id, user.user_id, body))

    @router.post(
        "/from-text",
        status_code=201,
        responses={
            **ACCESS_RESPONSES,
            422: {"description": "Wrong input, or a text without topics (TRAINING_TEMPLATE_TEXT_UNSUITABLE)"},
            429: {"description": "Too many drafts (DRAFT_LIMIT_REACHED). The next one is possible at available_at"},
            503: {"description": "The model gave no answer (TRAINING_TEMPLATE_DRAFT_UNAVAILABLE)"},
        },
    )
    async def create_from_pasted_text(
        workspace_id: UUID, user: CurrentUser, body: TemplateFromTextRequest
    ) -> TemplateResponse:
        """Let a model draft a template. It takes up to 50 seconds. The text itself is not stored.

        Save the draft after a check: only then can it be published.
        """
        details = await create_from_text(workspace_id, user.user_id, body.to_request())
        return TemplateResponse.from_details(details)

    @router.get("/{template_id}", responses=ACCESS_RESPONSES)
    async def get_one(workspace_id: UUID, template_id: UUID, user: CurrentUser) -> TemplateResponse:
        return TemplateResponse.from_details(await get_template(workspace_id, user.user_id, template_id))

    @router.get("/{template_id}/draft", responses=ACCESS_RESPONSES)
    async def get_template_draft(workspace_id: UUID, template_id: UUID, user: CurrentUser) -> DraftResponse:
        return DraftResponse.from_template(await get_draft(workspace_id, user.user_id, template_id))

    @router.put("/{template_id}/draft", responses={**ACCESS_RESPONSES, **ARCHIVED})
    async def save_template_draft(
        workspace_id: UUID, template_id: UUID, user: CurrentUser, body: TemplateContent
    ) -> DraftResponse:
        """Replace the draft. A published version stays in use until the next publication."""
        return DraftResponse.from_template(await save_draft(workspace_id, user.user_id, template_id, body))

    @router.post(
        "/{template_id}/versions",
        status_code=201,
        responses={
            **ACCESS_RESPONSES,
            409: {
                "description": "A generated draft was not saved after a check (TRAINING_TEMPLATE_DRAFT_NOT_REVIEWED),"
                " or the template is in the archive (TRAINING_TEMPLATE_ARCHIVED)"
            },
        },
    )
    async def publish(workspace_id: UUID, template_id: UUID, user: CurrentUser) -> VersionResponse:
        """Turn the draft into the next version, which never changes."""
        return VersionResponse.from_version(await publish_template(workspace_id, user.user_id, template_id))

    @router.get("/{template_id}/versions/{number}", responses=ACCESS_RESPONSES)
    async def get_template_version(
        workspace_id: UUID, template_id: UUID, number: int, user: CurrentUser
    ) -> VersionResponse:
        """Show a version with the expected answers, so only those who may edit can read it."""
        return VersionResponse.from_version(await get_version(workspace_id, user.user_id, template_id, number))

    @router.post("/{template_id}/archive", responses=ACCESS_RESPONSES)
    async def archive(workspace_id: UUID, template_id: UUID, user: CurrentUser) -> TemplateResponse:
        """Hide the template from the members. Its versions stay for the interviews that used them."""
        return TemplateResponse.from_details(await archive_template(workspace_id, user.user_id, template_id))

    return router
