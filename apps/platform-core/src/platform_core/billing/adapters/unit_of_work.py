from platform_core.billing.adapters.legacy_plans import LegacyPlanCopy
from platform_core.billing.adapters.pack_repository import PackRepository
from platform_core.billing.adapters.payment_repository import PaymentIssueRepository, PaymentRepository
from platform_core.billing.adapters.quiz_use_repository import QuizUseRepository
from platform_core.billing.adapters.repository import PlanRequestRepository, SubscriptionRepository
from platform_core.billing.adapters.usage_repository import CreditLedger, ReservationRepository, UsagePeriodRepository
from platform_core.billing.application.interfaces import (
    IBillingUnitOfWork,
    ICreditLedger,
    ILegacyPlanCopy,
    IPackRepository,
    IPlanRequestRepository,
    IQuizUseRepository,
    IReservationRepository,
    ISubscriptionRepository,
    IUsagePeriodRepository,
)
from platform_core.billing.application.payment_interfaces import IPaymentIssueRepository, IPaymentRepository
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
    def packs(self) -> IPackRepository:
        return PackRepository(self.session)

    @property
    def reservations(self) -> IReservationRepository:
        return ReservationRepository(self.session)

    @property
    def quiz_uses(self) -> IQuizUseRepository:
        return QuizUseRepository(self.session)

    @property
    def ledger(self) -> ICreditLedger:
        return CreditLedger(self.session)

    @property
    def payments(self) -> IPaymentRepository:
        return PaymentRepository(self.session)

    @property
    def payment_issues(self) -> IPaymentIssueRepository:
        return PaymentIssueRepository(self.session)

    @property
    def audit(self) -> IAuditLog:
        return SqlAlchemyAuditLog(self.session)

    @property
    def legacy_plans(self) -> ILegacyPlanCopy:
        return LegacyPlanCopy(self)
