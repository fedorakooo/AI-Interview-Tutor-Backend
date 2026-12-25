import logging
from collections.abc import Callable

from platform_core.learning.catalogue_file import SourceCatalogue
from platform_core.learning.interfaces import ILearningUnitOfWork
from platform_core.platform.clock import Clock

logger = logging.getLogger(__name__)


class LoadSources:
    """A step of a background task, so a database that is not ready yet only delays it.

    An older file never replaces a newer one, because during an update an instance of the previous release can start
    after one of the next.
    """

    def __init__(
        self,
        unit_of_work: Callable[[], ILearningUnitOfWork],
        read_file: Callable[[], SourceCatalogue],
        clock: Clock,
    ) -> None:
        self._unit_of_work = unit_of_work
        self._read_file = read_file
        self._clock = clock
        self._is_loaded = False

    async def __call__(self) -> bool:
        if not self._is_loaded:
            await self._load(self._read_file())
            self._is_loaded = True
        return False

    async def _load(self, catalogue: SourceCatalogue) -> None:
        async with self._unit_of_work() as uow:
            await uow.sources.lock()
            stored = await uow.sources.get_version()
            if stored is None or catalogue.version > stored:
                await uow.sources.replace(catalogue, self._clock())
                logger.info("Source catalogue loaded version=%s sources=%s", catalogue.version, len(catalogue.sources))
            elif catalogue.version == stored:
                if {item.without_review() for item in catalogue.sources} != await uow.sources.get_entries():
                    logger.error("The source catalogue changed without a new version, so it is ignored")
