"""How the quizzes of a workspace are counted. See IQuizUsage for the rules of the caller."""

from collections.abc import Callable
from uuid import UUID

from platform_core.billing.application.current_period import get_current_period
from platform_core.billing.application.interfaces import IBillingUnitOfWork, IQuizUsage
from platform_core.billing.application.subscriptions import read_subscription
from platform_core.billing.domain.errors import PlanRequiredError, QuizLimitExceededError, TrialNotActivatedError
from platform_core.billing.domain.plans import PlanLimits
from platform_core.platform.clock import Clock
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.workspaces.public import get_open_workspace, hold_open_workspace


class QuizUsage(IQuizUsage):
    def __init__(
        self, share: Callable[[SqlAlchemyUnitOfWork], IBillingUnitOfWork], limits: PlanLimits, clock: Clock
    ) -> None:
        """``share`` opens the transaction of the caller with the repositories of Billing."""
        self._share = share
        self._limits = limits
        self._clock = clock

    async def is_available(self, workspace_id: UUID, uow: SqlAlchemyUnitOfWork) -> bool:
        own = self._share(uow)
        workspace = await get_open_workspace(workspace_id, uow)
        subscription = await read_subscription(workspace_id, own, self._limits)
        try:
            current = await get_current_period(workspace, subscription, own, self._limits, self._clock)
        except (PlanRequiredError, TrialNotActivatedError):
            return False
        period = await own.usage_periods.find(current)
        used = await own.quiz_uses.count(period.id) if period else 0
        return used < subscription.quiz_limit(self._limits, self._clock())

    async def use(self, workspace_id: UUID, quiz_id: UUID, uow: SqlAlchemyUnitOfWork) -> None:
        own = self._share(uow)
        workspace = await hold_open_workspace(workspace_id, uow)
        # The plan cannot change any more, so its state and the time are read only now.
        subscription = await read_subscription(workspace_id, own, self._limits)
        current = await get_current_period(workspace, subscription, own, self._limits, self._clock)
        # The period stays locked, so the parallel requests are counted one after another.
        period = await own.usage_periods.open(current)
        if await own.quiz_uses.count(period.id) >= subscription.quiz_limit(self._limits, self._clock()):
            raise QuizLimitExceededError()
        await own.quiz_uses.add(quiz_id, period.id)

    async def give_back(self, quiz_id: UUID, uow: SqlAlchemyUnitOfWork) -> None:
        await self._share(uow).quiz_uses.give_back(quiz_id)
