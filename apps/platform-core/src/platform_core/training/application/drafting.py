"""What every draft from a text needs: a limit before the call of a model, and a record of its cost after it."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID, uuid4

from ai_providers import ModelCall

from platform_core.billing.public import IInterviewUsage, ModelUsage
from platform_core.identity.public import get_account
from platform_core.platform.clock import Clock
from platform_core.training.application.generated_draft import GeneratedDraft
from platform_core.training.application.interfaces import DraftRequest, ITemplateDrafter, ITrainingUnitOfWork
from platform_core.training.domain.errors import DraftLimitReachedError
from platform_core.workspaces.public import WorkspaceAccessDeniedError


@dataclass(frozen=True)
class DraftLimit:
    """How many drafts one person can ask for in any period of this length, in all workspaces together."""

    count: int
    period: timedelta


class Drafting:
    def __init__(
        self,
        unit_of_work: Callable[[], ITrainingUnitOfWork],
        drafter: ITemplateDrafter,
        usage: IInterviewUsage,
        limit: DraftLimit,
        clock: Clock,
    ) -> None:
        self._unit_of_work = unit_of_work
        self._drafter = drafter
        self._usage = usage
        self._limit = limit
        self._clock = clock

    async def count_attempt(self, user_id: UUID, uow: ITrainingUnitOfWork) -> None:
        """Call it last in a transaction that ends before ``draft``. A failed draft counts too, as it also costs money.

        The lock of the account makes parallel requests wait, so together they cannot pass the limit.
        """
        account = await get_account(user_id, uow, for_update=True)
        if account is None or account.is_blocked:
            raise WorkspaceAccessDeniedError()
        now = self._clock()
        since = now - self._limit.period
        blocking = await uow.draft_attempts.get_latest(user_id, since=since, skip=self._limit.count - 1)
        if blocking is not None:
            raise DraftLimitReachedError(blocking + self._limit.period)
        await uow.draft_attempts.add(user_id, now)

    async def draft(self, workspace_id: UUID, request: DraftRequest) -> GeneratedDraft:
        return await self.ask(workspace_id, lambda calls: self._drafter.draft(request, calls))

    async def ask[T](self, workspace_id: UUID, question: Callable[[list[ModelCall]], Awaitable[T]]) -> T:
        """The model answers slowly, so no transaction may be open."""
        calls: list[ModelCall] = []
        try:
            return await question(calls)
        finally:
            if calls:
                await self._record(workspace_id, calls)

    async def _record(self, workspace_id: UUID, calls: list[ModelCall]) -> None:
        now = self._clock()
        async with self._unit_of_work() as uow:
            for call in calls:
                usage = ModelUsage(
                    usage_id=uuid4(),
                    workspace_id=workspace_id,
                    provider=call.provider,
                    model=call.model,
                    input_tokens=call.input_tokens,
                    output_tokens=call.output_tokens,
                    occurred_at=now,
                )
                await self._usage.record_model_usage(usage, uow)
