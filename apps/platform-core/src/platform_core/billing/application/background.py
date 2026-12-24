import logging
from collections.abc import Callable
from datetime import timedelta

from platform_core.billing.application.interfaces import IBillingUnitOfWork, IPlanNotifier
from platform_core.platform.clock import Clock

logger = logging.getLogger(__name__)

BATCH_SIZE = 100
PLAN_END_NOTICE = timedelta(days=7)


class NotifyAboutPlanEnds:
    """Tells an organization once about every end of its plan. A prolonged plan has a new end and a new notice."""

    def __init__(self, unit_of_work: Callable[[], IBillingUnitOfWork], notifier: IPlanNotifier, clock: Clock) -> None:
        self._unit_of_work = unit_of_work
        self._notifier = notifier
        self._clock = clock

    async def __call__(self) -> bool:
        now = self._clock()
        async with self._unit_of_work() as uow:
            ending = await uow.subscriptions.take_ending(now, now + PLAN_END_NOTICE, BATCH_SIZE)
            for plan in ending:
                await self._notifier.plan_ends_soon(plan, uow)
        return len(ending) == BATCH_SIZE


class CheckUsage:
    """Compares the counters of the periods and the packs with the ledger and the reservations. It repairs nothing."""

    def __init__(self, unit_of_work: Callable[[], IBillingUnitOfWork]) -> None:
        self._unit_of_work = unit_of_work

    async def __call__(self) -> bool:
        async with self._unit_of_work() as uow:
            mismatches = await uow.ledger.find_mismatches()
        for item in mismatches:
            logger.error("Usage does not match the ledger %s", item)
        return False
