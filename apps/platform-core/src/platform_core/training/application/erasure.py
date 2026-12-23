"""How the interviews of a person or a workspace disappear from Core and from Interview Runtime.

Core deletes its rows and notes the sessions in one transaction. A background task then asks Runtime until it confirms,
so an outage of Runtime delays the erasure and never loses it.
"""

import logging
from collections.abc import Callable
from datetime import datetime
from uuid import UUID

from platform_core.identity.public import IAccountDeletionStep
from platform_core.platform.clock import Clock
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.training.application.interfaces import IRuntimeData, ITrainingUnitOfWork, RuntimeErasureError
from platform_core.training.domain.errors import (
    SessionKeptByOrganizationError,
    SessionNotFinishedError,
    SessionNotFoundError,
)
from platform_core.workspaces.public import (
    FORMER_MEMBER_TEXTS_LIFETIME,
    Invitation,
    IRetentionStep,
    IWorkspaceStep,
    Permission,
    Workspace,
    WorkspaceKind,
    require_access,
)

logger = logging.getLogger(__name__)

type JoinTraining = Callable[[SqlAlchemyUnitOfWork], ITrainingUnitOfWork]


class EraseRuntimeData:
    """A step of a background task. The next attempt is planned before the request, and no transaction is open in it."""

    def __init__(self, unit_of_work: Callable[[], ITrainingUnitOfWork], runtime: IRuntimeData, clock: Clock) -> None:
        self._unit_of_work = unit_of_work
        self._runtime = runtime
        self._clock = clock

    async def __call__(self) -> bool:
        async with self._unit_of_work() as uow:
            erasure = await uow.runtime_erasures.take(self._clock())
        if erasure is None:
            return False
        try:
            await self._runtime.erase(erasure.session_id, only_cv=erasure.only_cv)
        except RuntimeErasureError as error:
            logger.warning(
                "Interview data is not erased yet session_id=%s attempts=%s reason=%s",
                erasure.session_id,
                erasure.attempts,
                error,
            )
            return True
        async with self._unit_of_work() as uow:
            await uow.runtime_erasures.finish(erasure)
        return True


class DeleteInterview:
    """A person deletes one interview of the personal workspace. It still counts as used."""

    def __init__(self, unit_of_work: Callable[[], ITrainingUnitOfWork], clock: Clock) -> None:
        self._unit_of_work = unit_of_work
        self._clock = clock

    async def __call__(self, workspace_id: UUID, user_id: UUID, session_id: UUID) -> None:
        async with self._unit_of_work() as uow:
            access = await require_access(workspace_id, user_id, Permission.VIEW, uow)
            if access.workspace.kind != WorkspaceKind.PERSONAL:
                raise SessionKeptByOrganizationError()
            session = await uow.sessions.get(session_id, for_update=True)
            if session is None or (session.workspace_id, session.user_id) != (workspace_id, user_id):
                raise SessionNotFoundError()
            if session.is_open:
                raise SessionNotFinishedError()
            await uow.sessions.delete(session_id)
            await uow.runtime_erasures.add([session_id], self._clock(), user_id=user_id)
            uow.audit.record(
                "training.session_deleted",
                actor_user_id=user_id,
                target_type="interview_session",
                target_id=session_id,
                workspace_id=workspace_id,
            )


class EraseSessionsOfAccount(IAccountDeletionStep):
    """An organization keeps the fact of the interview, without the person and the copy of the CV.

    It runs after the memberships have ended, because the workspaces are locked before the sessions, and before the
    personal workspace is deleted, because its sessions disappear together with it.
    """

    def __init__(self, join: JoinTraining, clock: Clock) -> None:
        self._join = join
        self._clock = clock

    async def run(self, user_id: UUID, uow: SqlAlchemyUnitOfWork) -> None:
        training, now = self._join(uow), self._clock()
        await training.runtime_erasures.add(await training.sessions.erase_person(user_id, now), now, user_id=user_id)

    async def is_finished(self, user_id: UUID, uow: SqlAlchemyUnitOfWork) -> bool:
        return not await self._join(uow).runtime_erasures.has_any(user_id)


class LimitSessionsOfFormerMember(IWorkspaceStep):
    """The copy of the CV goes at once. The transcript and the texts of the report wait for a return of the person."""

    def __init__(self, join: JoinTraining, clock: Clock) -> None:
        self._join = join
        self._clock = clock

    async def workspace_created(self, workspace: Workspace, uow: SqlAlchemyUnitOfWork) -> None: ...

    async def workspace_closed(self, workspace_id: UUID, user_id: UUID, uow: SqlAlchemyUnitOfWork) -> None: ...

    async def invitation_created(self, invitation: Invitation, uow: SqlAlchemyUnitOfWork) -> None: ...

    async def member_joined(self, workspace_id: UUID, user_id: UUID, uow: SqlAlchemyUnitOfWork) -> None:
        """Texts whose time is over are lost, even if the task has not erased them yet."""
        await self._join(uow).sessions.keep_texts(workspace_id, user_id, self._clock())

    async def member_added(self, workspace_id: UUID, user_id: UUID, uow: SqlAlchemyUnitOfWork) -> None: ...

    async def member_left(self, workspace_id: UUID, user_id: UUID, uow: SqlAlchemyUnitOfWork) -> None:
        training, now = self._join(uow), self._clock()
        with_cv = await training.sessions.limit_texts(workspace_id, user_id, now + FORMER_MEMBER_TEXTS_LIFETIME)
        await training.runtime_erasures.add(with_cv, now, user_id=user_id, only_cv=True)


class DeleteOldSessions(IRetentionStep):
    """The report of a session goes with it."""

    def __init__(self, join: JoinTraining, clock: Clock) -> None:
        self._join = join
        self._clock = clock

    async def delete_expired(self, workspace_id: UUID, before: datetime, uow: SqlAlchemyUnitOfWork) -> None:
        training = self._join(uow)
        deleted = await training.sessions.delete_finished(workspace_id, before)
        await training.runtime_erasures.add(deleted, self._clock())
        if deleted:
            logger.info("Old interview sessions deleted workspace_id=%s count=%s", workspace_id, len(deleted))

    async def erase_workspace(self, workspace_id: UUID, uow: SqlAlchemyUnitOfWork) -> None:
        training = self._join(uow)
        await training.runtime_erasures.add(await training.sessions.delete_all(workspace_id), self._clock())
