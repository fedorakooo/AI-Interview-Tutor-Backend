from abc import ABC, abstractmethod
from collections.abc import Callable, Collection
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from platform_core.billing.application.payment_interfaces import IPaymentIssueRepository, IPaymentRepository
from platform_core.billing.domain.credits import LedgerEntry, ModelPrice, ModelUsage
from platform_core.billing.domain.packs import InterviewPack
from platform_core.billing.domain.plan_request import PlanRequest, PlanRequestStatus
from platform_core.billing.domain.plans import Plan
from platform_core.billing.domain.reservation import Reservation, ReservationStatus
from platform_core.billing.domain.subscription import Subscription
from platform_core.billing.domain.usage_period import UsageChange, UsagePeriod
from platform_core.platform.audit.log import IAuditLog
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork


@dataclass(frozen=True)
class EndingPlan:
    workspace_id: UUID
    ends_at: datetime


@dataclass(frozen=True)
class UsageMismatch:
    """A period or a pack whose counters differ from the ledger or from its reservations."""

    period_id: UUID | None
    used: int
    reserved: int
    used_in_ledger: int
    settled_reservations: int
    held_reservations: int
    pack_id: UUID | None = None


class ISubscriptionRepository(ABC):
    """A caller that changes a subscription holds the lock of its workspace."""

    @abstractmethod
    async def get(self, workspace_id: UUID) -> Subscription:
        """Every workspace has a subscription, so a missing one is an error in the data."""

    @abstractmethod
    async def add(self, subscription: Subscription) -> None: ...

    @abstractmethod
    async def save(self, subscription: Subscription) -> None: ...

    @abstractmethod
    async def take_ending(self, now: datetime, until: datetime, limit: int) -> list[EndingPlan]:
        """Return the plans of organizations that end in this time and mark them, so each end is returned once."""


class IPlanRequestRepository(ABC):
    @abstractmethod
    async def get(self, request_id: UUID) -> PlanRequest | None: ...

    @abstractmethod
    async def get_open(self, workspace_id: UUID, plan: Plan) -> PlanRequest | None: ...

    @abstractmethod
    async def find(self, status: PlanRequestStatus | None, *, limit: int, offset: int) -> tuple[list[PlanRequest], int]:
        """Return one page from the oldest request, and the number of all matching requests."""

    @abstractmethod
    async def add(self, request: PlanRequest) -> None: ...

    @abstractmethod
    async def save(self, request: PlanRequest) -> None: ...

    @abstractmethod
    async def cancel_open(self, workspace_id: UUID, user_id: UUID, now: datetime) -> None: ...


class IUsagePeriodRepository(ABC):
    @abstractmethod
    async def find(self, period: UsagePeriod) -> UsagePeriod | None:
        """Return the stored state of the period, or None before its first use."""

    @abstractmethod
    async def open(self, period: UsagePeriod) -> UsagePeriod:
        """Return the stored period and lock it. The first call creates it, also when several run in parallel."""

    @abstractmethod
    async def lock(self, period_id: UUID) -> None: ...

    @abstractmethod
    async def raise_limit(self, period_id: UUID, limit: int) -> None:
        """Keep the current limit when it is not lower."""

    @abstractmethod
    async def try_reserve(self, period_id: UUID, amount: int) -> bool:
        """Check the limit and raise the counter in one statement."""

    @abstractmethod
    async def change(self, period_id: UUID, change: UsageChange) -> UsagePeriod: ...

    @abstractmethod
    async def save_threshold(self, period: UsagePeriod) -> None: ...


class IPackRepository(ABC):
    """The locks are taken in one order: the workspace, the period, the packs."""

    @abstractmethod
    async def find_active(self, workspace_id: UUID, now: datetime, *, for_update: bool = False) -> list[InterviewPack]:
        """Return the packs that have not expired, from the nearest end."""

    @abstractmethod
    async def find_all_active(self, now: datetime) -> list[InterviewPack]: ...

    @abstractmethod
    async def get_by_payment(self, payment_id: str, *, for_update: bool = False) -> InterviewPack | None: ...

    @abstractmethod
    async def add(self, pack: InterviewPack) -> None: ...

    @abstractmethod
    async def save_refunded(self, pack: InterviewPack) -> None: ...

    @abstractmethod
    async def change(self, pack_id: UUID, change: UsageChange) -> None: ...


class IReservationRepository(ABC):
    """A caller that changes a reservation holds the lock of its period."""

    @abstractmethod
    async def get(self, operation_id: UUID) -> Reservation | None: ...

    @abstractmethod
    async def get_statuses(self, operation_ids: Collection[UUID]) -> dict[UUID, ReservationStatus]: ...

    @abstractmethod
    async def add(self, reservation: Reservation) -> bool:
        """Return False if the operation already has a reservation."""

    @abstractmethod
    async def save_status(self, reservation: Reservation) -> None: ...


class IQuizUseRepository(ABC):
    """A caller that adds a use holds the lock of the period, so nobody else counts at the same time."""

    @abstractmethod
    async def count(self, period_id: UUID) -> int:
        """Return the uses that were not given back."""

    @abstractmethod
    async def add(self, quiz_id: UUID, period_id: UUID) -> None: ...

    @abstractmethod
    async def give_back(self, quiz_id: UUID) -> None: ...


class ICreditLedger(ABC):
    @abstractmethod
    async def add(self, entry: LedgerEntry) -> None:
        """Adding an entry with the same id again has no effect."""

    @abstractmethod
    async def get_price(self, provider: str, model: str, moment: datetime) -> ModelPrice | None: ...

    @abstractmethod
    async def find_mismatches(self) -> list[UsageMismatch]: ...


class IPlanNotifier(ABC):
    """Tells the owner and the admins of an organization about its plan. Notifications implements it with emails.

    The messages are stored in the transaction of the caller.
    """

    @abstractmethod
    async def interviews_used(self, period: UsagePeriod, percent: int, uow: SqlAlchemyUnitOfWork) -> None: ...

    @abstractmethod
    async def plan_ends_soon(self, plan: EndingPlan, uow: SqlAlchemyUnitOfWork) -> None: ...


class IInterviewUsage(ABC):
    """Counts the interviews of a workspace in the transaction of the caller.

    One interview is one operation, whatever its duration. The charge, the release and the refund can come in any
    order and more than once, and the result is the same. They raise ReservationNotFoundError for an unknown
    operation, for example after the workspace was deleted.

    Every transaction takes its locks in this order: account, workspace, rows of the caller, usage period. A foreign
    key locks the row that it refers to, so a caller that adds a row of a user locks the account first. The caller
    changes its own rows before it calls these methods, and uses one operation in a transaction.
    """

    @abstractmethod
    async def check_available(self, workspace_id: UUID, uow: SqlAlchemyUnitOfWork) -> None:
        """Raise the error that ``reserve`` would raise for a new operation now. It holds nothing and locks nothing.

        It is for work that costs money before the interview exists. Later ``reserve`` still decides.
        """

    @abstractmethod
    async def count_available(self, workspace_id: UUID, uow: SqlAlchemyUnitOfWork) -> int:
        """Return how many interviews ``reserve`` could still hold now. It is 0 when no plan is in force."""

    @abstractmethod
    async def reserve(
        self, workspace_id: UUID, operation_id: UUID, uow: SqlAlchemyUnitOfWork, *, expires_at: datetime
    ) -> Reservation:
        """Hold one interview in the current period. A repeated operation returns its reservation as it is now.

        ``expires_at`` is the last moment when the interview can start. The method checks no access. It raises
        WorkspaceNotFoundError, PlanRequiredError, TrialNotActivatedError, UsageLimitExceededError or
        OperationConflictError, and then it has changed nothing.
        """

    @abstractmethod
    async def settle(self, operation_id: UUID, uow: SqlAlchemyUnitOfWork, *, started_at: datetime) -> Reservation:
        """Charge the interview after its first answer, also when the reservation was already released.

        ``started_at`` is the moment of the answer, not of the message. A start after ``expires_at`` is not charged.
        """

    @abstractmethod
    async def release(self, operation_id: UUID, uow: SqlAlchemyUnitOfWork) -> Reservation:
        """Give back an interview that did not start in time. A charged one stays charged."""

    @abstractmethod
    async def refund(self, operation_id: UUID, uow: SqlAlchemyUnitOfWork) -> Reservation:
        """Give back an interview that failed through our fault. No later message charges it again."""

    @abstractmethod
    async def record_model_usage(self, usage: ModelUsage, uow: SqlAlchemyUnitOfWork) -> None:
        """Store the cost of one call to a model. Without a known price it is stored as unpriced."""


class IQuizUsage(ABC):
    """Counts the quizzes of a workspace in the transaction of the caller. They never take an interview or a pack.

    The locks are the same as in IInterviewUsage: account, workspace, rows of the caller, usage period.
    """

    @abstractmethod
    async def is_available(self, workspace_id: UUID, uow: SqlAlchemyUnitOfWork) -> bool:
        """Tell whether ``use`` would succeed now. It holds nothing."""

    @abstractmethod
    async def use(self, workspace_id: UUID, quiz_id: UUID, uow: SqlAlchemyUnitOfWork) -> None:
        """Count one new quiz in the current period. The method checks no access.

        It raises WorkspaceNotFoundError, PlanRequiredError, TrialNotActivatedError or QuizLimitExceededError.
        """

    @abstractmethod
    async def give_back(self, quiz_id: UUID, uow: SqlAlchemyUnitOfWork) -> None:
        """Return the use of a quiz that failed through our fault. A repeated call changes nothing."""


class IBillingUnitOfWork(SqlAlchemyUnitOfWork):
    """Extends the common unit of work, because the functions of Workspaces and Identity join its transaction."""

    @property
    @abstractmethod
    def subscriptions(self) -> ISubscriptionRepository: ...

    @property
    @abstractmethod
    def plan_requests(self) -> IPlanRequestRepository: ...

    @property
    @abstractmethod
    def usage_periods(self) -> IUsagePeriodRepository: ...

    @property
    @abstractmethod
    def packs(self) -> IPackRepository: ...

    @property
    @abstractmethod
    def reservations(self) -> IReservationRepository: ...

    @property
    @abstractmethod
    def quiz_uses(self) -> IQuizUseRepository: ...

    @property
    @abstractmethod
    def ledger(self) -> ICreditLedger: ...

    @property
    @abstractmethod
    def payments(self) -> IPaymentRepository: ...

    @property
    @abstractmethod
    def payment_issues(self) -> IPaymentIssueRepository: ...

    @property
    @abstractmethod
    def audit(self) -> IAuditLog: ...


class IPaymentLock(ABC):
    """Lets the operations with the payments of one workspace run one after another, in all processes.

    A call to the provider can take seconds, so it happens under this lock and outside a transaction. Otherwise the
    row of the workspace would stay locked, and nobody could reserve an interview. The state that is read from the
    provider under the lock is newer than everything that was stored before. The lock is taken before the rows.
    """

    @abstractmethod
    def hold(self, workspace_id: UUID) -> AbstractAsyncContextManager[Callable[[], IBillingUnitOfWork]]:
        """Return the unit of work for all transactions of the operation. Raises PaymentBusyError after a long wait."""
