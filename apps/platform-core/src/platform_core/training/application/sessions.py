"""Interview sessions as business objects. Interview Runtime conducts the interview itself."""

import hashlib
import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from jwt_handler.handlers import InterviewSessionTokenIssuer
from shared_models.assessment import CvPolicy
from shared_models.interview import CvSnapshot, InterviewContext, TrainingTemplateSnapshot

from platform_core.billing.public import IInterviewUsage, ReservationNotFoundError
from platform_core.candidate_profile.public import get_cv_snapshot
from platform_core.identity.public import IAccountDeletionStep, get_account
from platform_core.platform.clock import Clock
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.training.application.interfaces import (
    ConnectionToken,
    CreatedSession,
    IInterviewSessions,
    ITrainingUnitOfWork,
    NewInterviewSession,
    Session,
)
from platform_core.training.application.interview_content import keep_topics
from platform_core.training.domain.errors import (
    ActiveSessionError,
    IdempotencyConflictError,
    InterviewDraftNotFoundError,
    SelfTrainingDisabledError,
    SessionCvNotAcceptedError,
    SessionCvRequiredError,
    SessionNotFoundError,
)
from platform_core.training.domain.session import (
    CONNECTION_TOKEN_LIFETIME,
    EXPIRY_GRACE,
    START_WINDOW,
    InterviewSession,
)
from platform_core.workspaces.public import (
    Permission,
    Workspace,
    WorkspaceAccessDeniedError,
    WorkspaceKind,
    WorkspaceNotFoundError,
    hold_open_workspace,
    require_access,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _Basis:
    """What the interview is about. A draft has no stored version, and the context gets the number 1 for it."""

    title: str
    template: TrainingTemplateSnapshot
    version: int = 1
    version_id: UUID | None = None


class InterviewSessions(IInterviewSessions):
    def __init__(
        self, join: Callable[[SqlAlchemyUnitOfWork], ITrainingUnitOfWork], usage: IInterviewUsage, clock: Clock
    ) -> None:
        """``join`` opens the transaction of the caller with the repositories of this module."""
        self._join = join
        self._usage = usage
        self._clock = clock

    async def create(
        self,
        request: NewInterviewSession,
        uow: SqlAlchemyUnitOfWork,
        *,
        check_new: Callable[[], Awaitable[None]] | None = None,
    ) -> CreatedSession:
        training = self._join(uow)
        workspace_id, user_id = request.workspace_id, request.user_id
        # The lock lets one creation of a person run at a time, so a parallel repeat finds the session of the first.
        account = await get_account(user_id, uow, for_update=True)
        workspace = await hold_open_workspace(workspace_id, uow)
        await require_access(workspace_id, user_id, Permission.TAKE_INTERVIEWS, uow)
        if account is None or account.is_blocked:
            raise WorkspaceAccessDeniedError()

        request_hash = _hash(request)
        if existing := await training.sessions.get_by_key(workspace_id, user_id, request.idempotency_key):
            if existing.request_hash != request_hash:
                raise IdempotencyConflictError()
            return _to_created(existing, is_new=False)

        if request.source is None:
            check_self_training(workspace)
        if active_id := await training.sessions.get_active_id(workspace_id, user_id):
            raise ActiveSessionError(active_id)
        if check_new is not None:
            await check_new()

        session = await self._build(request, request_hash, training)
        await training.sessions.add(session)
        await self._usage.reserve(workspace_id, session.id, uow, expires_at=session.start_deadline)
        training.audit.record(
            "training.session_created",
            actor_user_id=user_id,
            target_type="interview_session",
            target_id=session.id,
            workspace_id=workspace_id,
            details={
                "template_version_id": str(session.template_version_id) if session.template_version_id else None,
                "with_cv": request.cv_id is not None,
                "source_kind": request.source.kind if request.source else None,
            },
        )
        return _to_created(session, is_new=True)

    async def _build(self, request: NewInterviewSession, request_hash: str, uow: ITrainingUnitOfWork) -> Session:
        session_id, now = uuid4(), self._clock()
        basis = await (_take_draft(request, now, uow) if request.draft else _read_version(request, uow))
        template = basis.template
        context = InterviewContext(
            session_id=session_id,
            workspace_id=request.workspace_id,
            template=template,
            template_version=basis.version,
            level=template.level,
            cv_policy=template.cv_policy,
            cv=await _copy_cv(request, template.cv_policy, uow),
            language=template.language.value,
            start_deadline=now + START_WINDOW,
        )
        return InterviewSession(
            id=session_id,
            workspace_id=request.workspace_id,
            user_id=request.user_id,
            title=basis.title,
            template_version_id=basis.version_id,
            source=request.source,
            context=context,
            idempotency_key=request.idempotency_key,
            request_hash=request_hash,
            created_at=now,
            start_deadline=context.start_deadline,
        )


class StartSession:
    """A person starts an interview on their own."""

    def __init__(self, unit_of_work: Callable[[], ITrainingUnitOfWork], sessions: IInterviewSessions) -> None:
        self._unit_of_work = unit_of_work
        self._sessions = sessions

    async def __call__(self, request: NewInterviewSession) -> CreatedSession:
        async with self._unit_of_work() as uow:
            return await self._sessions.create(request, uow)


class IssueConnectionToken:
    """The right to take part is checked again for every token."""

    def __init__(
        self, unit_of_work: Callable[[], ITrainingUnitOfWork], issuer: InterviewSessionTokenIssuer, clock: Clock
    ) -> None:
        self._unit_of_work = unit_of_work
        self._issuer = issuer
        self._clock = clock

    async def __call__(self, workspace_id: UUID, user_id: UUID, session_id: UUID) -> ConnectionToken:
        async with self._unit_of_work() as uow:
            await _require_participant(workspace_id, user_id, uow)
            session = await uow.sessions.get(session_id)
        if session is None or (session.workspace_id, session.user_id) != (workspace_id, user_id):
            raise SessionNotFoundError()
        session.check_open()
        expires_at = (self._clock() + CONNECTION_TOKEN_LIFETIME).replace(microsecond=0)
        return ConnectionToken(self._issuer.issue(session_id, expires_at), expires_at)


class GetSessionContext:
    """Runtime asks for every connection, so this reads only four rows by their keys and locks nothing.

    A person without the right to take part gets the same answer as for an unknown session.
    """

    def __init__(self, unit_of_work: Callable[[], ITrainingUnitOfWork]) -> None:
        self._unit_of_work = unit_of_work

    async def __call__(self, session_id: UUID) -> InterviewContext:
        async with self._unit_of_work() as uow:
            session = await uow.sessions.get(session_id)
            if session is None or session.user_id is None or session.context is None:
                raise SessionNotFoundError()
            try:
                await _require_participant(session.workspace_id, session.user_id, uow)
            except (WorkspaceNotFoundError, WorkspaceAccessDeniedError) as error:
                raise SessionNotFoundError() from error
        session.check_connection()
        return session.context


class ExpireSessions:
    """A step of a background task. Several instances can run it, because each one skips the rows of the others.

    It holds one session per transaction. A message about a start waits for the row or makes the task skip it.
    """

    def __init__(self, unit_of_work: Callable[[], ITrainingUnitOfWork], usage: IInterviewUsage, clock: Clock) -> None:
        self._unit_of_work = unit_of_work
        self._usage = usage
        self._clock = clock

    async def __call__(self) -> bool:
        now = self._clock()
        async with self._unit_of_work() as uow:
            session = await uow.sessions.take_overdue(now - EXPIRY_GRACE)
            if session is None or not session.expire(now):
                return False
            await uow.sessions.save(session)
            try:
                await self._usage.release(session.id, uow)
            except ReservationNotFoundError:
                # Without this the same session would stop the task for all the others.
                logger.error("Expired interview session has no reservation session_id=%s", session.id)
        logger.info("Interview session expired session_id=%s", session.id)
        return True


class EraseSessionsOfAccount(IAccountDeletionStep):
    """An organization keeps the fact of the interview, without the person and the copy of the CV.

    It runs after the memberships have ended, because the workspaces are locked before the sessions.
    """

    def __init__(self, join: Callable[[SqlAlchemyUnitOfWork], ITrainingUnitOfWork]) -> None:
        self._join = join

    async def run(self, user_id: UUID, uow: SqlAlchemyUnitOfWork) -> None:
        await self._join(uow).sessions.erase_person(user_id)


def check_self_training(workspace: Workspace) -> None:
    """The rule is about the workspace, so it applies to the owner too."""
    if workspace.kind == WorkspaceKind.ORGANIZATION and not workspace.personal_features_enabled:
        raise SelfTrainingDisabledError()


async def _read_version(request: NewInterviewSession, uow: ITrainingUnitOfWork) -> _Basis:
    assert request.template_version_id is not None
    version = await uow.get_published_version(
        request.template_version_id,
        request.workspace_id,
        level=request.level,
        language=request.language,
        accept_archived=request.accept_archived,
    )
    return _Basis(version.title, version.snapshot, version.number, version.id)


async def _take_draft(request: NewInterviewSession, now: datetime, uow: ITrainingUnitOfWork) -> _Basis:
    """A draft starts one interview. The account is locked, so two requests cannot take the same draft.

    A repeated request never comes here, because its key finds the session. A refused one keeps the draft.
    """
    assert request.draft is not None
    draft = await uow.interview_drafts.get(request.workspace_id, request.user_id, request.draft.draft_id)
    if draft is None or draft.expires_at <= now:
        raise InterviewDraftNotFoundError()
    content = keep_topics(draft.content, request.draft.topic_ids)
    await uow.interview_drafts.delete(draft.id)
    return _Basis(content.title, content.template)


async def _require_participant(workspace_id: UUID, user_id: UUID, uow: ITrainingUnitOfWork) -> None:
    await require_access(workspace_id, user_id, Permission.TAKE_INTERVIEWS, uow)
    account = await get_account(user_id, uow)
    if account is None or account.is_blocked:
        raise WorkspaceAccessDeniedError()


async def _copy_cv(request: NewInterviewSession, policy: CvPolicy, uow: ITrainingUnitOfWork) -> CvSnapshot | None:
    if request.cv_id is None:
        if policy == CvPolicy.REQUIRED:
            raise SessionCvRequiredError()
        return None
    if policy == CvPolicy.NONE:
        raise SessionCvNotAcceptedError()
    return await get_cv_snapshot(request.cv_id, request.workspace_id, request.user_id, uow)


def _hash(request: NewInterviewSession) -> str:
    """Tell a repeated request from another one with the same key."""
    source = request.source
    content: dict[str, Any] = {
        "template_version_id": str(request.template_version_id),
        "level": request.level,
        "language": request.language,
        "cv_id": str(request.cv_id) if request.cv_id else None,
        "source": [source.kind, str(source.id)] if source else None,
    }
    # Without a draft the hash stays as it was before the drafts, so the old keys still work.
    if request.draft:
        content["draft"] = [str(request.draft.draft_id), sorted(request.draft.topic_ids)]
    return hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()


def _to_created(session: Session, *, is_new: bool) -> CreatedSession:
    return CreatedSession(
        id=session.id,
        status=session.status,
        title=session.title,
        template_version_id=session.template_version_id,
        created_at=session.created_at,
        start_deadline=session.start_deadline,
        is_new=is_new,
    )
