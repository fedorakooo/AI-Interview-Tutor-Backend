"""A person pastes the description of a job, sees the topics and then starts an interview about them."""

from collections.abc import Callable
from datetime import timedelta
from uuid import UUID, uuid4

from platform_core.billing.public import IInterviewUsage
from platform_core.identity.public import get_account
from platform_core.platform.clock import Clock
from platform_core.training.application.drafting import Drafting
from platform_core.training.application.interfaces import Draft, DraftRequest, ITrainingUnitOfWork
from platform_core.training.application.interview_content import build_interview_content
from platform_core.training.application.sessions import check_self_training
from platform_core.training.domain.interview_draft import InterviewDraft
from platform_core.workspaces.public import Permission, require_access


class DraftInterview:
    """It reserves no interview, so a failed draft costs the person nothing."""

    def __init__(
        self,
        unit_of_work: Callable[[], ITrainingUnitOfWork],
        drafting: Drafting,
        usage: IInterviewUsage,
        lifetime: timedelta,
        clock: Clock,
    ) -> None:
        self._unit_of_work = unit_of_work
        self._drafting = drafting
        self._usage = usage
        self._lifetime = lifetime
        self._clock = clock

    async def __call__(self, workspace_id: UUID, user_id: UUID, request: DraftRequest) -> Draft:
        async with self._unit_of_work() as uow:
            access = await require_access(workspace_id, user_id, Permission.TAKE_INTERVIEWS, uow)
            check_self_training(access.workspace)
            await self._usage.check_available(workspace_id, uow)
            await self._drafting.count_attempt(user_id, uow)

        generated = await self._drafting.draft(workspace_id, request)
        draft_id, now = uuid4(), self._clock()
        draft = InterviewDraft(
            id=draft_id,
            workspace_id=workspace_id,
            user_id=user_id,
            content=build_interview_content(generated, draft_id, level=request.level, language=request.language),
            created_at=now,
            expires_at=now + self._lifetime,
        )
        async with self._unit_of_work() as uow:
            # The new row refers to the account and the workspace, so the account is locked first. The right could be
            # lost during the call. The start of the interview checks everything else again.
            await get_account(user_id, uow, for_update=True)
            await require_access(workspace_id, user_id, Permission.TAKE_INTERVIEWS, uow)
            await uow.interview_drafts.add(draft)
        return draft


class DeleteOldDrafts:
    """A step of a background task."""

    def __init__(self, unit_of_work: Callable[[], ITrainingUnitOfWork], limit_period: timedelta, clock: Clock) -> None:
        self._unit_of_work = unit_of_work
        self._limit_period = limit_period
        self._clock = clock

    async def __call__(self) -> bool:
        now = self._clock()
        async with self._unit_of_work() as uow:
            await uow.interview_drafts.delete_expired(now)
            await uow.draft_attempts.delete_before(now - self._limit_period)
        return False
