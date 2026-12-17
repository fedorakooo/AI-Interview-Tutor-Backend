from platform_core.billing.adapters.legacy_plans import LegacyPlanCopy
from platform_core.billing.adapters.repository import PlanRequestRepository, SubscriptionRepository
from platform_core.billing.adapters.usage_repository import CreditLedger, ReservationRepository, UsagePeriodRepository
from platform_core.billing.application.interfaces import (
    IBillingUnitOfWork,
    ICreditLedger,
    ILegacyPlanCopy,
    IPlanRequestRepository,
    IReservationRepository,
    ISubscriptionRepository,
    IUsagePeriodRepository,
)
from platform_core.platform.audit.log import IAuditLog, SqlAlchemyAuditLog


class BillingUnitOfWork(IBillingUnitOfWork):
    @property
    def subscriptions(self) -> ISubscriptionRepository:
        return SubscriptionRepository(self.session)

    @property
    def plan_requests(self) -> IPlanRequestRepository:
        return PlanRequestRepository(self.session)

    @property
    def usage_periods(self) -> IUsagePeriodRepository:
        return UsagePeriodRepository(self.session)

    @property
    def reservations(self) -> IReservationRepository:
        return ReservationRepository(self.session)

    @property
    def ledger(self) -> ICreditLedger:
        return CreditLedger(self.session)

    @property
    def audit(self) -> IAuditLog:
        return SqlAlchemyAuditLog(self.session)

    @property
    def legacy_plans(self) -> ILegacyPlanCopy:
        return LegacyPlanCopy(self)
