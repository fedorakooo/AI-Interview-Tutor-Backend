from platform_core.billing.application.interfaces import IBillingUnitOfWork
from platform_core.billing.domain.errors import PlanRequiredError, TrialNotActivatedError
from platform_core.billing.domain.plans import Plan, PlanLimits
from platform_core.billing.domain.subscription import Subscription
from platform_core.billing.domain.usage_period import UsagePeriod
from platform_core.identity.public import get_account
from platform_core.platform.clock import Clock
from platform_core.workspaces.public import Workspace


async def get_current_period(
    workspace: Workspace, subscription: Subscription, own: IBillingUnitOfWork, limits: PlanLimits, clock: Clock
) -> UsagePeriod:
    """Return the period as it is before its first use. Raises PlanRequiredError or TrialNotActivatedError."""
    current = subscription.current_period(limits, clock())
    if current is None:
        raise PlanRequiredError()
    if current.plan == Plan.TRIAL:
        owner = await get_account(workspace.owner_user_id, own)
        if owner is None or not owner.is_email_verified:
            raise TrialNotActivatedError()
    return current
