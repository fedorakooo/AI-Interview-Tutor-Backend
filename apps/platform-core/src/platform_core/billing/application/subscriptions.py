from uuid import UUID

from platform_core.billing.application.interfaces import IBillingUnitOfWork
from platform_core.billing.domain.plans import PlanLimits
from platform_core.billing.domain.subscription import Subscription


async def read_subscription(workspace_id: UUID, uow: IBillingUnitOfWork, limits: PlanLimits) -> Subscription:
    """Return the plan that decides what the workspace may do. Every check of a limit starts here.

    The stored plan stays as it is, so the limits come back when the installation is configured with them again. Never
    save the result.
    """
    subscription = await uow.subscriptions.get(workspace_id)
    return subscription.without_limits() if limits.is_unlimited else subscription
