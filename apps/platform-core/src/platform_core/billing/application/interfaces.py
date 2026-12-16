from abc import ABC, abstractmethod
from datetime import datetime
from uuid import UUID

from platform_core.billing.domain.plan_request import PlanRequest, PlanRequestStatus
from platform_core.billing.domain.plans import Plan
from platform_core.billing.domain.subscription import Subscription
from platform_core.platform.audit.log import IAuditLog
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.workspaces.public import Workspace


class ISubscriptionRepository(ABC):
    """A caller that changes a subscription holds the lock of its workspace."""

    @abstractmethod
    async def get(self, workspace_id: UUID) -> Subscription:
        """Every workspace has a subscription, so a missing one is an error in the data."""

    @abstractmethod
    async def add(self, subscription: Subscription) -> None: ...

    @abstractmethod
    async def save(self, subscription: Subscription) -> None: ...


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


class ILegacyPlanCopy(ABC):
    """TEMP(step-5.12): the old columns with the plan. Nothing else writes them."""

    @abstractmethod
    async def refresh(self, workspace: Workspace, subscription: Subscription) -> None: ...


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
    def audit(self) -> IAuditLog: ...

    @property
    @abstractmethod
    def legacy_plans(self) -> ILegacyPlanCopy: ...
