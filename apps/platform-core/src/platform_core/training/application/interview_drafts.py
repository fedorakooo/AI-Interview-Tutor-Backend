"""A person sees the topics of an interview first and then starts it.

The topics come from the description of a job, or another module chooses them.
"""

from collections.abc import Callable, Mapping
from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

from platform_core.billing.public import IInterviewUsage
from platform_core.identity.public import get_account
from platform_core.platform.clock import Clock
from platform_core.training.application.content import TemplateContent
from platform_core.training.application.drafting import Drafting
from platform_core.training.application.interfaces import (
    ChosenTopics,
    Draft,
    DraftRequest,
    IInterviewDrafts,
    ITopicWriter,
    ITrainingUnitOfWork,
)
from platform_core.training.application.interview_content import build_chosen_content, build_interview_content
from platform_core.training.application.sessions import check_self_training
from platform_core.training.domain.interview_draft import InterviewDraft
from platform_core.workspaces.public import Permission, require_access


class _Drafts:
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

    async def _allow(self, workspace_id: UUID, user_id: UUID) -> None:
        async with self._unit_of_work() as uow:
            access = await require_access(workspace_id, user_id, Permission.TAKE_INTERVIEWS, uow)
            check_self_training(access.workspace)
            await self._usage.check_available(workspace_id, uow)
            await self._drafting.count_attempt(user_id, uow)

    async def _store(
        self,
        workspace_id: UUID,
        user_id: UUID,
        draft_id: UUID,
        content: TemplateContent,
        topic_reasons: Mapping[str, Mapping[str, Any]] | None = None,
    ) -> Draft:
        now = self._clock()
        draft = InterviewDraft(
            id=draft_id,
            workspace_id=workspace_id,
            user_id=user_id,
            content=content,
            created_at=now,
            expires_at=now + self._lifetime,
            topic_reasons=topic_reasons,
        )
        async with self._unit_of_work() as uow:
            # The new row refers to the account and the workspace, so the account is locked first. The right could be
            # lost during the call. The start of the interview checks everything else again.
            await get_account(user_id, uow, for_update=True)
            await require_access(workspace_id, user_id, Permission.TAKE_INTERVIEWS, uow)
            await uow.interview_drafts.add(draft)
        return draft


class DraftInterview(_Drafts):
    async def __call__(self, workspace_id: UUID, user_id: UUID, request: DraftRequest) -> Draft:
        await self._allow(workspace_id, user_id)
        generated, draft_id = await self._drafting.draft(workspace_id, request), uuid4()
        content = build_interview_content(generated, draft_id, level=request.level, language=request.language)
        return await self._store(workspace_id, user_id, draft_id, content)


class DraftChosenTopics(_Drafts, IInterviewDrafts):
    def __init__(
        self,
        unit_of_work: Callable[[], ITrainingUnitOfWork],
        drafting: Drafting,
        writer: ITopicWriter,
        usage: IInterviewUsage,
        lifetime: timedelta,
        clock: Clock,
    ) -> None:
        super().__init__(unit_of_work, drafting, usage, lifetime, clock)
        self._writer = writer

    async def create(self, workspace_id: UUID, user_id: UUID, request: ChosenTopics) -> Draft:
        await self._allow(workspace_id, user_id)
        texts = await self._drafting.ask(workspace_id, lambda calls: self._writer.write(request, calls))
        draft_id = uuid4()
        content, reasons = build_chosen_content(request, texts, draft_id)
        return await self._store(workspace_id, user_id, draft_id, content, reasons)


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
