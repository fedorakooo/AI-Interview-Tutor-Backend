import logging
from collections.abc import Callable
from datetime import UTC, datetime
from uuid import UUID, uuid4

from contracts.messaging.cv_analysis import CVAnalysisJobMessage
from contracts.messaging.delayed_retry import MESSAGE_LIFETIME

from platform_core.candidate_profile.entities import CvDocument, CvFile
from platform_core.candidate_profile.errors import (
    CvConsentRequiredError,
    CvLimitReachedError,
    CvNotFoundError,
    CvStorageError,
)
from platform_core.candidate_profile.interfaces import ICvStorage
from platform_core.candidate_profile.policies import MAX_CVS_IN_WORKSPACE, build_object_key, check_file, clean_filename
from platform_core.candidate_profile.unit_of_work import CandidateProfileUnitOfWork
from platform_core.identity.public import ConsentKind, get_account, has_current_consent
from platform_core.workspaces.public import Permission, require_access

logger = logging.getLogger(__name__)


class AnalysisRequests:
    """Sends a CV to the worker through the outbox, so the task cannot be lost after the commit."""

    def __init__(self, queue: str) -> None:
        self._queue = queue

    async def add(self, cv: CvDocument, uow: CandidateProfileUnitOfWork) -> None:
        # The name of the file is left out: the worker does not need it, and it often holds the name of the person.
        now = datetime.now(UTC)
        job = CVAnalysisJobMessage(
            correlation_id=cv.correlation_id,
            user_id=cv.user_id,
            s3_object_key=cv.object_key,
            published_at=now,
        )
        # The path of the file holds the id of the person, so the outbox must not keep it after the publication.
        await uow.outbox.add_task(self._queue, job, uuid4(), secret_expires_at=now + MESSAGE_LIFETIME)


class UploadCv:
    def __init__(
        self, unit_of_work: Callable[[], CandidateProfileUnitOfWork], storage: ICvStorage, requests: AnalysisRequests
    ) -> None:
        self._unit_of_work = unit_of_work
        self._storage = storage
        self._requests = requests

    async def __call__(self, workspace_id: UUID, user_id: UUID, file: CvFile) -> CvDocument:
        check_file(file)
        # A refused upload must not reach the storage, so the rules are checked once before it.
        async with self._unit_of_work() as uow:
            await self._check_rules(workspace_id, user_id, uow)

        correlation_id = uuid4()
        cv = CvDocument(
            workspace_id=workspace_id,
            user_id=user_id,
            correlation_id=correlation_id,
            object_key=build_object_key(user_id, correlation_id),
            original_filename=clean_filename(file.filename),
        )
        await self._storage.put(cv.object_key, file.content)
        try:
            async with self._unit_of_work() as uow:
                # Parallel uploads of one user wait here, so each of them counts the CVs of the others. The account
                # comes before the workspace, like in the deletion of an account.
                await get_account(user_id, uow, for_update=True)
                await self._check_rules(workspace_id, user_id, uow, for_update=True)
                await uow.cvs.add(cv)
                await self._requests.add(cv, uow)
                uow.audit.record(
                    "cv.uploaded", actor_user_id=user_id, target_type="cv", target_id=cv.id, workspace_id=workspace_id
                )
        except Exception:
            await self._forget_file(cv)
            raise
        return cv

    async def _check_rules(
        self, workspace_id: UUID, user_id: UUID, uow: CandidateProfileUnitOfWork, *, for_update: bool = False
    ) -> None:
        await require_access(workspace_id, user_id, Permission.MANAGE_OWN_CVS, uow, for_update=for_update)
        if not await has_current_consent(user_id, ConsentKind.CV_AI_PROVIDER, uow):
            raise CvConsentRequiredError()
        if await uow.cvs.count(workspace_id, user_id) >= MAX_CVS_IN_WORKSPACE:
            raise CvLimitReachedError()

    async def _forget_file(self, cv: CvDocument) -> None:
        try:
            await self._storage.delete(cv.object_key)
        except CvStorageError as error:
            # The cleanup of the files without a record deletes it a day later.
            logger.warning("File of a refused CV stays for the cleanup cv_id=%s error=%s", cv.id, error)


class ListCvs:
    def __init__(self, unit_of_work: Callable[[], CandidateProfileUnitOfWork]) -> None:
        self._unit_of_work = unit_of_work

    async def __call__(self, workspace_id: UUID, user_id: UUID) -> list[CvDocument]:
        async with self._unit_of_work() as uow:
            await require_access(workspace_id, user_id, Permission.MANAGE_OWN_CVS, uow)
            return await uow.cvs.find(workspace_id, user_id)


class GetCv:
    def __init__(self, unit_of_work: Callable[[], CandidateProfileUnitOfWork]) -> None:
        self._unit_of_work = unit_of_work

    async def __call__(self, workspace_id: UUID, user_id: UUID, cv_id: UUID) -> CvDocument:
        async with self._unit_of_work() as uow:
            await require_access(workspace_id, user_id, Permission.MANAGE_OWN_CVS, uow)
            cv = await uow.cvs.get(workspace_id, user_id, cv_id)
        if cv is None:
            raise CvNotFoundError()
        return cv


class DeleteCv:
    """Deletes the data at once. The file goes in the background, which repeats until the storage confirms it."""

    def __init__(self, unit_of_work: Callable[[], CandidateProfileUnitOfWork]) -> None:
        self._unit_of_work = unit_of_work

    async def __call__(self, workspace_id: UUID, user_id: UUID, cv_id: UUID) -> None:
        async with self._unit_of_work() as uow:
            await require_access(workspace_id, user_id, Permission.MANAGE_OWN_CVS, uow)
            if not await uow.cvs.delete(user_id=user_id, workspace_id=workspace_id, cv_id=cv_id):
                raise CvNotFoundError()
            uow.audit.record(
                "cv.deleted", actor_user_id=user_id, target_type="cv", target_id=cv_id, workspace_id=workspace_id
            )
