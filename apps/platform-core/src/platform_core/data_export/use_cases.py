import hashlib
import logging
import secrets
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID, uuid4

from platform_core.assessment.public import RuntimeUnavailableError
from platform_core.candidate_profile.public import CvStorageError, ICvStorage, build_export_key, forget_file
from platform_core.data_export.contents import PersonalData
from platform_core.data_export.entities import DataExport, ExportStatus
from platform_core.data_export.errors import ExportNotFoundError, ExportNotReadyError, ExportUnavailableError
from platform_core.data_export.interfaces import IDataExportUnitOfWork
from platform_core.identity.public import IAccountDeletionStep, get_account
from platform_core.platform.clock import Clock
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork

logger = logging.getLogger(__name__)

ZIP = "application/zip"


@dataclass(frozen=True)
class ExportLink:
    token: str = field(repr=False)
    expires_at: datetime


class RequestExport:
    def __init__(self, unit_of_work: Callable[[], IDataExportUnitOfWork], clock: Clock) -> None:
        self._unit_of_work = unit_of_work
        self._clock = clock

    async def __call__(self, user_id: UUID) -> DataExport:
        """Return the export that is being made, or start a new one in place of the old copy."""
        now, export_id = self._clock(), uuid4()
        async with self._unit_of_work() as uow:
            # The lock lets one request of a person run at a time.
            await get_account(user_id, uow, for_update=True)
            previous = await uow.exports.get_by_user(user_id, for_update=True)
            if previous is not None:
                if previous.status == ExportStatus.PENDING:
                    return previous
                await _delete(previous, uow)
            export = DataExport(
                id=export_id,
                user_id=user_id,
                object_key=build_export_key(user_id, export_id),
                requested_at=now,
                next_attempt_at=now,
            )
            await uow.exports.add(export)
            uow.audit.record("data_export.requested", actor_user_id=user_id, target_type="user", target_id=user_id)
            return export


class GetExport:
    def __init__(self, unit_of_work: Callable[[], IDataExportUnitOfWork]) -> None:
        self._unit_of_work = unit_of_work

    async def __call__(self, user_id: UUID) -> DataExport:
        async with self._unit_of_work() as uow:
            export = await uow.exports.get_by_user(user_id)
        if export is None:
            raise ExportNotFoundError()
        return export


class CreateExportLink:
    """The link works without a sign-in, so it lives only for minutes. The database keeps the hash of its token."""

    def __init__(self, unit_of_work: Callable[[], IDataExportUnitOfWork], clock: Clock) -> None:
        self._unit_of_work = unit_of_work
        self._clock = clock

    async def __call__(self, user_id: UUID) -> ExportLink:
        now, token = self._clock(), secrets.token_urlsafe(32)
        async with self._unit_of_work() as uow:
            export = await uow.exports.get_by_user(user_id, for_update=True)
            if export is None:
                raise ExportNotFoundError()
            if not export.is_ready(now):
                raise ExportNotReadyError()
            expires_at = export.set_link(_hash_token(token), now)
            await uow.exports.save(export)
            uow.audit.record("data_export.link_created", actor_user_id=user_id, target_type="user", target_id=user_id)
        return ExportLink(token, expires_at)


class DownloadExport:
    def __init__(self, unit_of_work: Callable[[], IDataExportUnitOfWork], storage: ICvStorage, clock: Clock) -> None:
        self._unit_of_work = unit_of_work
        self._storage = storage
        self._clock = clock

    async def __call__(self, token: str) -> bytes:
        async with self._unit_of_work() as uow:
            export = await uow.exports.get_by_token(_hash_token(token))
        if export is None or not export.is_link_valid(self._clock()):
            raise ExportNotFoundError()
        try:
            content = await self._storage.get(export.object_key)
        except CvStorageError as error:
            raise ExportUnavailableError() from error
        if content is None:
            raise ExportNotFoundError()
        return content


class BuildExports:
    """A step of a background task. No transaction is open while it reads the transcripts and the files."""

    def __init__(
        self,
        unit_of_work: Callable[[], IDataExportUnitOfWork],
        personal_data: PersonalData,
        storage: ICvStorage,
        clock: Clock,
    ) -> None:
        self._unit_of_work = unit_of_work
        self._personal_data = personal_data
        self._storage = storage
        self._clock = clock

    async def __call__(self) -> bool:
        async with self._unit_of_work() as uow:
            export = await uow.exports.take_due(self._clock())
            if export is None:
                return False
            has_begun = export.begin(self._clock())
            await uow.exports.save(export)
        if not has_begun:
            logger.error("Data export failed export_id=%s attempts=%s", export.id, export.attempts)
            return True
        try:
            content = await self._personal_data.pack(export.user_id)
            await self._storage.put(export.object_key, content, ZIP)
        except (RuntimeUnavailableError, CvStorageError) as error:
            logger.warning(
                "Data export waits for another attempt export_id=%s attempts=%s reason=%s",
                export.id,
                export.attempts,
                error,
            )
            return True
        async with self._unit_of_work() as uow:
            stored = await uow.exports.get(export.id)
            if stored is None:
                # The account was deleted meanwhile, and the file must not outlive it.
                await forget_file(export.object_key, uow)
            else:
                stored.complete(self._clock())
                await uow.exports.save(stored)
        logger.info("Data export is ready export_id=%s", export.id)
        return True


class DeleteExpiredExports:
    """A step of a background task."""

    def __init__(self, unit_of_work: Callable[[], IDataExportUnitOfWork], clock: Clock) -> None:
        self._unit_of_work = unit_of_work
        self._clock = clock

    async def __call__(self) -> bool:
        async with self._unit_of_work() as uow:
            export = await uow.exports.take_expired(self._clock())
            if export is not None:
                await _delete(export, uow)
        return export is not None


class DeleteExportOfAccount(IAccountDeletionStep):
    """The file waits for its deletion next to the files of the CVs, whose step tells when all of them are gone."""

    def __init__(self, join: Callable[[SqlAlchemyUnitOfWork], IDataExportUnitOfWork]) -> None:
        self._join = join

    async def run(self, user_id: UUID, uow: SqlAlchemyUnitOfWork) -> None:
        own = self._join(uow)
        export = await own.exports.get_by_user(user_id, for_update=True)
        if export is not None:
            await _delete(export, own)


async def _delete(export: DataExport, uow: IDataExportUnitOfWork) -> None:
    await uow.exports.delete(export.id)
    await forget_file(export.object_key, uow)


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()
