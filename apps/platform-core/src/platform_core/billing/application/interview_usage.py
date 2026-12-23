"""How the interviews of a workspace are counted. See IInterviewUsage for the rules of the caller."""

from collections.abc import Callable
from datetime import datetime
from uuid import UUID, uuid5

from platform_core.billing.application.interfaces import IBillingUnitOfWork, IInterviewUsage, IPlanNotifier
from platform_core.billing.domain.credits import LedgerEntry, LedgerEntryKind, ModelUsage
from platform_core.billing.domain.errors import (
    OperationConflictError,
    PlanRequiredError,
    ReservationNotFoundError,
    TrialNotActivatedError,
    UsageLimitExceededError,
)
from platform_core.billing.domain.packs import choose_pack
from platform_core.billing.domain.plans import Plan, PlanLimits
from platform_core.billing.domain.reservation import Reservation
from platform_core.billing.domain.usage_period import UsageChange, UsagePeriod
from platform_core.identity.public import get_account
from platform_core.platform.clock import Clock
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.workspaces.public import Workspace, get_open_workspace, hold_open_workspace

# An interview of any duration counts as one.
INTERVIEW = 1


class InterviewUsage(IInterviewUsage):
    def __init__(
        self,
        share: Callable[[SqlAlchemyUnitOfWork], IBillingUnitOfWork],
        limits: PlanLimits,
        notifier: IPlanNotifier,
        clock: Clock,
    ) -> None:
        """``share`` opens the transaction of the caller with the repositories of Billing."""
        self._share = share
        self._limits = limits
        self._notifier = notifier
        self._clock = clock

    async def check_available(self, workspace_id: UUID, uow: SqlAlchemyUnitOfWork) -> None:
        if await self._count_left(workspace_id, uow) < INTERVIEW:
            raise UsageLimitExceededError()

    async def count_available(self, workspace_id: UUID, uow: SqlAlchemyUnitOfWork) -> int:
        try:
            return await self._count_left(workspace_id, uow)
        except (PlanRequiredError, TrialNotActivatedError):
            return 0

    async def reserve(
        self, workspace_id: UUID, operation_id: UUID, uow: SqlAlchemyUnitOfWork, *, expires_at: datetime
    ) -> Reservation:
        own = self._share(uow)
        if found := await _find(own, workspace_id, operation_id):
            return found
        workspace = await hold_open_workspace(workspace_id, uow)
        # The plan cannot change any more, so its state and the time are read only now.
        current = await self._get_current_period(workspace, own)
        period = await own.usage_periods.open(current)
        # The same operation could finish while this one waited for the period.
        if found := await _find(own, workspace_id, operation_id):
            return found
        reservation = Reservation(operation_id, workspace_id, period.id, INTERVIEW, expires_at)
        if not await own.usage_periods.try_reserve(period.id, INTERVIEW):
            reservation.pack_id = await self._reserve_in_pack(workspace_id, own)
        if await own.reservations.add(reservation):
            return reservation
        # The same operation has just reserved in another period, for example on the boundary of two months.
        released = UsageChange(reserved=-INTERVIEW)
        if reservation.pack_id:
            await own.packs.change(reservation.pack_id, released)
        else:
            await own.usage_periods.change(period.id, released)
        found = await _find(own, workspace_id, operation_id)
        if found is None:
            raise OperationConflictError()
        return found

    async def settle(self, operation_id: UUID, uow: SqlAlchemyUnitOfWork, *, started_at: datetime) -> Reservation:
        own = self._share(uow)
        reservation = await _lock(own, operation_id)
        if change := reservation.settle(started_at):
            await self._apply(own, reservation, change, LedgerEntryKind.INTERVIEW_SETTLED)
        return reservation

    async def release(self, operation_id: UUID, uow: SqlAlchemyUnitOfWork) -> Reservation:
        own = self._share(uow)
        reservation = await _lock(own, operation_id)
        if change := reservation.release():
            await self._apply(own, reservation, change)
        return reservation

    async def refund(self, operation_id: UUID, uow: SqlAlchemyUnitOfWork) -> Reservation:
        own = self._share(uow)
        reservation = await _lock(own, operation_id)
        if change := reservation.refund():
            await self._apply(own, reservation, change, LedgerEntryKind.INTERVIEW_REFUNDED)
        return reservation

    async def record_model_usage(self, usage: ModelUsage, uow: SqlAlchemyUnitOfWork) -> None:
        own = self._share(uow)
        reservation = await own.reservations.get(usage.operation_id) if usage.operation_id else None
        price = await own.ledger.get_price(usage.provider, usage.model, usage.occurred_at)
        await own.ledger.add(
            LedgerEntry(
                entry_id=usage.usage_id,
                kind=LedgerEntryKind.MODEL_USAGE,
                workspace_id=usage.workspace_id,
                occurred_at=usage.occurred_at,
                period_id=reservation.period_id if reservation else None,
                operation_id=usage.operation_id,
                amount=usage.cost(price),
                provider=usage.provider,
                model=usage.model,
                input_tokens=usage.input_tokens,
                output_tokens=usage.output_tokens,
            )
        )

    async def _count_left(self, workspace_id: UUID, uow: SqlAlchemyUnitOfWork) -> int:
        own = self._share(uow)
        current = await self._get_current_period(await get_open_workspace(workspace_id, uow), own)
        period = await own.usage_periods.find(current) or current
        packs = await own.packs.find_active(workspace_id, self._clock())
        # A period can be overused by a late interview, and the packs do not pay for it.
        return max(0, period.interview_limit - period.used - period.reserved) + sum(item.available for item in packs)

    async def _reserve_in_pack(self, workspace_id: UUID, own: IBillingUnitOfWork) -> UUID:
        """Take the interview from the pack that expires first. All packs are locked, so the choice stays right."""
        packs = await own.packs.find_active(workspace_id, self._clock(), for_update=True)
        pack = choose_pack(packs, INTERVIEW)
        if pack is None:
            raise UsageLimitExceededError()
        await own.packs.change(pack.id, UsageChange(reserved=INTERVIEW))
        return pack.id

    async def _get_current_period(self, workspace: Workspace, own: IBillingUnitOfWork) -> UsagePeriod:
        subscription = await own.subscriptions.get(workspace.id)
        current = subscription.current_period(self._limits, self._clock())
        if current is None:
            raise PlanRequiredError()
        if current.plan == Plan.TRIAL:
            owner = await get_account(workspace.owner_user_id, own)
            if owner is None or not owner.is_email_verified:
                raise TrialNotActivatedError()
        return current

    async def _apply(
        self,
        own: IBillingUnitOfWork,
        reservation: Reservation,
        change: UsageChange,
        kind: LedgerEntryKind | None = None,
    ) -> None:
        await own.reservations.save_status(reservation)
        if kind is not None and change.used:
            await own.ledger.add(
                LedgerEntry(
                    # A reservation is charged and refunded at most once.
                    entry_id=uuid5(reservation.id, kind),
                    kind=kind,
                    workspace_id=reservation.workspace_id,
                    occurred_at=self._clock(),
                    period_id=reservation.period_id,
                    pack_id=reservation.pack_id,
                    operation_id=reservation.operation_id,
                    interviews=change.used,
                )
            )
        if reservation.pack_id:
            await own.packs.change(reservation.pack_id, change)
            return
        period = await own.usage_periods.change(reservation.period_id, change)
        # The period is locked, so only one of the parallel charges passes a threshold.
        if period.plan.is_for_organizations and change.used > 0 and (percent := period.take_threshold()):
            await own.usage_periods.save_threshold(period)
            await self._notifier.interviews_used(period, percent, own)


async def _find(own: IBillingUnitOfWork, workspace_id: UUID, operation_id: UUID) -> Reservation | None:
    found = await own.reservations.get(operation_id)
    if found is not None and found.workspace_id != workspace_id:
        raise OperationConflictError()
    return found


async def _lock(own: IBillingUnitOfWork, operation_id: UUID) -> Reservation:
    """Lock the period and read the reservation again. Its period never changes, so the first read is enough for it."""
    found = await own.reservations.get(operation_id)
    if found is not None:
        await own.usage_periods.lock(found.period_id)
        found = await own.reservations.get(operation_id)
    if found is None:
        raise ReservationNotFoundError()
    return found
