from abc import ABC, abstractmethod
from datetime import datetime
from uuid import UUID

from platform_core.data_export.entities import DataExport
from platform_core.platform.audit.log import IAuditLog
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork


class IDataExportRepository(ABC):
    @abstractmethod
    async def add(self, export: DataExport) -> None: ...

    @abstractmethod
    async def save(self, export: DataExport) -> None: ...

    @abstractmethod
    async def get(self, export_id: UUID) -> DataExport | None:
        """Lock the export."""

    @abstractmethod
    async def get_by_user(self, user_id: UUID, *, for_update: bool = False) -> DataExport | None: ...

    @abstractmethod
    async def get_by_token(self, token_hash: str) -> DataExport | None: ...

    @abstractmethod
    async def take_due(self, now: datetime) -> DataExport | None:
        """Lock the pending one that has waited longest and skip those that another process has locked."""

    @abstractmethod
    async def take_expired(self, now: datetime) -> DataExport | None: ...

    @abstractmethod
    async def delete(self, export_id: UUID) -> None: ...


class IDataExportUnitOfWork(SqlAlchemyUnitOfWork):
    """Extends the common unit of work, because the functions of the other modules join its transaction."""

    @property
    @abstractmethod
    def exports(self) -> IDataExportRepository: ...

    @property
    @abstractmethod
    def audit(self) -> IAuditLog: ...
