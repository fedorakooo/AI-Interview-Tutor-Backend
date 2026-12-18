from datetime import UTC, datetime
from uuid import UUID, uuid4

from pydantic import BaseModel
from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from platform_core.training.adapters.models import TrainingTemplateORM, TrainingTemplateVersionORM
from platform_core.training.application.content import CatalogueTemplate, TemplateContent
from platform_core.training.application.interfaces import (
    CatalogueEntry,
    ICatalogueRepository,
    ITemplateRepository,
    TemplateDetails,
)
from platform_core.training.domain.template import OrganizationTemplate, TemplateVersion

# Any constant works, as long as no other code takes the same advisory lock.
CATALOGUE_LOCK = 5_020_001

IS_LATEST_VERSION = and_(
    TrainingTemplateVersionORM.template_id == TrainingTemplateORM.id,
    TrainingTemplateVersionORM.number == TrainingTemplateORM.latest_version,
)


class TemplateRepository(ITemplateRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(
        self, workspace_id: UUID, template_id: UUID, *, for_update: bool = False
    ) -> OrganizationTemplate[TemplateContent] | None:
        query = select(TrainingTemplateORM).where(
            TrainingTemplateORM.id == template_id, TrainingTemplateORM.workspace_id == workspace_id
        )
        if for_update:
            query = query.with_for_update()
        row = await self._session.scalar(query.execution_options(populate_existing=True))
        return _to_template(row) if row else None

    async def find(self, workspace_id: UUID) -> list[TemplateDetails]:
        rows = await self._session.execute(
            select(TrainingTemplateORM, TrainingTemplateVersionORM)
            .outerjoin(TrainingTemplateVersionORM, IS_LATEST_VERSION)
            .where(TrainingTemplateORM.workspace_id == workspace_id)
            .order_by(TrainingTemplateORM.created_at.desc(), TrainingTemplateORM.id)
        )
        return [
            TemplateDetails(_to_template(template), to_version(version, TemplateContent) if version else None)
            for template, version in rows.tuples()
        ]

    async def get_version(
        self, workspace_id: UUID, template_id: UUID, number: int
    ) -> TemplateVersion[TemplateContent] | None:
        row = await self._session.scalar(
            select(TrainingTemplateVersionORM)
            .join(TrainingTemplateORM, TrainingTemplateORM.id == TrainingTemplateVersionORM.template_id)
            .where(
                TrainingTemplateORM.workspace_id == workspace_id,
                TrainingTemplateVersionORM.template_id == template_id,
                TrainingTemplateVersionORM.number == number,
            )
        )
        return to_version(row, TemplateContent) if row else None

    async def add(self, template: OrganizationTemplate[TemplateContent]) -> None:
        self._session.add(
            _fill(
                TrainingTemplateORM(
                    id=template.id,
                    workspace_id=template.workspace_id,
                    created_by=template.created_by,
                    created_at=template.created_at,
                ),
                template,
            )
        )
        await self._session.flush()

    async def save(self, template: OrganizationTemplate[TemplateContent]) -> None:
        _fill(await self._session.get_one(TrainingTemplateORM, template.id), template)
        await self._session.flush()

    async def add_version(self, version: TemplateVersion[TemplateContent]) -> None:
        await _add_version(self._session, version)


class CatalogueRepository(ICatalogueRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def lock(self) -> None:
        await self._session.execute(select(func.pg_advisory_xact_lock(CATALOGUE_LOCK)))

    async def find(self) -> list[CatalogueEntry]:
        rows = await self._session.execute(
            select(TrainingTemplateORM.catalogue_key, TrainingTemplateVersionORM)
            .join(TrainingTemplateVersionORM, IS_LATEST_VERSION)
            .where(TrainingTemplateORM.workspace_id.is_(None))
            .order_by(TrainingTemplateORM.catalogue_key)
        )
        return [CatalogueEntry(str(key), to_version(version, CatalogueTemplate)) for key, version in rows.tuples()]

    async def add(self, key: str) -> UUID:
        now = datetime.now(UTC)
        row = TrainingTemplateORM(id=uuid4(), catalogue_key=key, created_at=now, updated_at=now)
        self._session.add(row)
        await self._session.flush()
        return row.id

    async def add_version(self, version: TemplateVersion[CatalogueTemplate]) -> None:
        await _add_version(self._session, version)
        template = await self._session.get_one(TrainingTemplateORM, version.template_id)
        template.latest_version, template.updated_at = version.number, version.published_at
        await self._session.flush()


async def _add_version[ContentT: BaseModel](session: AsyncSession, version: TemplateVersion[ContentT]) -> None:
    session.add(
        TrainingTemplateVersionORM(
            id=version.id,
            template_id=version.template_id,
            number=version.number,
            content=version.content.model_dump(mode="json"),
            published_by=version.published_by,
            published_at=version.published_at,
        )
    )
    await session.flush()


def _fill(row: TrainingTemplateORM, template: OrganizationTemplate[TemplateContent]) -> TrainingTemplateORM:
    row.draft = template.draft.model_dump(mode="json") if template.draft else None
    row.draft_needs_review = template.draft_needs_review
    row.latest_version = template.latest_version
    row.archived_at = template.archived_at
    row.updated_at = template.updated_at
    return row


def _to_template(row: TrainingTemplateORM) -> OrganizationTemplate[TemplateContent]:
    assert row.workspace_id is not None and row.created_by is not None
    return OrganizationTemplate(
        id=row.id,
        workspace_id=row.workspace_id,
        created_by=row.created_by,
        created_at=row.created_at,
        updated_at=row.updated_at,
        draft=TemplateContent.model_validate(row.draft) if row.draft else None,
        draft_needs_review=row.draft_needs_review,
        latest_version=row.latest_version,
        archived_at=row.archived_at,
    )


def to_version[ContentT: BaseModel](
    row: TrainingTemplateVersionORM, content: type[ContentT]
) -> TemplateVersion[ContentT]:
    return TemplateVersion(
        id=row.id,
        template_id=row.template_id,
        number=row.number,
        content=content.model_validate(row.content),
        published_at=row.published_at,
        published_by=row.published_by,
    )
