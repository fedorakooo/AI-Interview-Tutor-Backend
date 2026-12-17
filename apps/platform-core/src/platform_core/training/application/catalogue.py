"""The system templates: files in the repository that every instance loads after its start."""

import logging
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from uuid import UUID

from platform_core.training.application.content import CatalogueFile
from platform_core.training.application.interfaces import CatalogueEntry, ITrainingUnitOfWork
from platform_core.training.domain.template import TemplateVersion
from platform_core.workspaces.public import Permission, require_access

logger = logging.getLogger(__name__)


class ListCatalogue:
    def __init__(self, unit_of_work: Callable[[], ITrainingUnitOfWork]) -> None:
        self._unit_of_work = unit_of_work

    async def __call__(self, workspace_id: UUID, user_id: UUID) -> list[CatalogueEntry]:
        async with self._unit_of_work() as uow:
            await require_access(workspace_id, user_id, Permission.VIEW, uow)
            return await uow.catalogue.find()


class LoadCatalogue:
    """A step of a background task, so a database that is not ready yet only delays it.

    It adds new templates and higher versions. An older file never replaces a newer version, because during an update
    an instance of the previous release can start after one of the next.
    """

    def __init__(
        self, unit_of_work: Callable[[], ITrainingUnitOfWork], read_files: Callable[[], Sequence[CatalogueFile]]
    ) -> None:
        self._unit_of_work = unit_of_work
        self._read_files = read_files
        self._is_loaded = False

    async def __call__(self) -> bool:
        if not self._is_loaded:
            await self._load(self._read_files())
            self._is_loaded = True
        return False

    async def _load(self, files: Sequence[CatalogueFile]) -> None:
        async with self._unit_of_work() as uow:
            await uow.catalogue.lock()
            stored = {item.key: item.current for item in await uow.catalogue.find()}
            for file in files:
                current = stored.get(file.key)
                if current is None:
                    template_id = await uow.catalogue.add(file.key)
                elif file.version > current.number:
                    template_id = current.template_id
                else:
                    if file.version == current.number and file.template != current.content:
                        logger.error("Catalogue file %s changed without a new version, so it is ignored", file.key)
                    continue
                await uow.catalogue.add_version(
                    TemplateVersion(template_id, file.version, file.template, published_at=datetime.now(UTC))
                )
