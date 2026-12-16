import logging
from collections.abc import Callable
from datetime import UTC, datetime
from uuid import UUID, uuid4

from shared_models.messaging.cv_analysis import CVAnalysisJobMessage

from platform_core.candidate_profile.entities import CvDocument, CvFile
from platform_core.candidate_profile.errors import (
    CvConsentRequiredError,
    CvLimitReachedError,
    CvNotFoundError,
    CvStorageError,
)
from platform_core.candidate_profile.interfaces import ICvStorage
from platform_core.candidate_profile.policies import MAX_CVS_IN_WORKSPACE, check_file, clean_filename, object_key
from platform_core.candidate_profile.unit_of_work import CandidateProfileUnitOfWork
from platform_core.identity.public import ConsentKind, get_account, has_current_consent
from platform_core.workspaces.public import Permission, get_personal_workspace, require_access

logger = logging.getLogger(__name__)


class AnalysisRequests:
    """Sends a CV to the worker through the outbox, so the task cannot be lost after the commit."""

    def __init__(self, queue: str) -> None:
        self._queue = queue

    async def add(self, cv: CvDocument, uow: CandidateProfileUnitOfWork) -> None:
        # The name of the file is left out: the worker does not need it, and it often holds the name of the person.
        job = CVAnalysisJobMessage(
            correlation_id=cv.correlation_id,
            user_id=cv.user_id,
            s3_object_key=cv.object_key,
            published_at=datetime.now(UTC),
        )
        await uow.outbox.add_task(self._queue, job, uuid4())


class UploadCv:
    def __init__(
        self, unit_of_work: Callable[[], CandidateProfileUnitOfWork], storage: ICvStorage, requests: AnalysisRequests
    ) -> None:
        self._unit_of_work = unit_of_work
        self._storage = storage
        self._requests = requests

    async def __call__(self, workspace_id: UUID, user_id: UUID, file: CvFile) -> CvDocument:
        return await self._upload(workspace_id, user_id, file, needs_consent=True)

    async def to_personal_workspace(self, user_id: UUID, file: CvFile) -> CvDocument:
        """TEMP(step-5.12): the current frontend does not ask for the consent until step 5.8."""
        async with self._unit_of_work() as uow:
            workspace = await get_personal_workspace(user_id, uow)
        return await self._upload(workspace.id, user_id, file, needs_consent=False)

    async def _upload(self, workspace_id: UUID, user_id: UUID, file: CvFile, *, needs_consent: bool) -> CvDocument:
        check_file(file)
        # A refused upload must not reach the storage, so the rules are checked once before it.
        async with self._unit_of_work() as uow:
            await self._check_rules(workspace_id, user_id, uow, needs_consent=needs_consent)

        correlation_id = uuid4()
        cv = CvDocument(
            workspace_id=workspace_id,
            user_id=user_id,
            correlation_id=correlation_id,
            object_key=object_key(user_id, correlation_id),
            original_filename=clean_filename(file.filename),
        )
        await self._storage.put(cv.object_key, file.content)
        try:
            async with self._unit_of_work() as uow:
                # Parallel uploads of one user wait here, so each of them counts the CVs of the others. The account
                # comes before the workspace, like in the deletion of an account.
                await get_account(user_id, uow, for_update=True)
                await self._check_rules(workspace_id, user_id, uow, needs_consent=needs_consent, for_update=True)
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
        self,
        workspace_id: UUID,
        user_id: UUID,
        uow: CandidateProfileUnitOfWork,
        *,
        needs_consent: bool,
        for_update: bool = False,
    ) -> None:
        await require_access(workspace_id, user_id, Permission.MANAGE_OWN_CVS, uow, for_update=for_update)
        if needs_consent and not await has_current_consent(user_id, ConsentKind.CV_AI_PROVIDER, uow):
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

    async def get_from_personal_workspace(self, user_id: UUID, correlation_id: UUID | None) -> CvDocument:
        """TEMP(step-5.12): without an id it is the newest CV."""
        async with self._unit_of_work() as uow:
            workspace = await get_personal_workspace(user_id, uow)
            cvs = await uow.cvs.find(workspace.id, user_id)
        found = next((cv for cv in cvs if correlation_id in (None, cv.correlation_id)), None)
        if found is None:
            raise CvNotFoundError()
        return found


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
