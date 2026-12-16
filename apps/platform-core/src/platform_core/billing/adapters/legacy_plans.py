"""TEMP(step-5.12): repeats the plan in ``users.subscription_tier`` and ``organizations.plan``.

A plan that ends does not change the copy, because nothing happens at that moment. Do not use it to check rights.
"""

from platform_core.billing.application.interfaces import ILegacyPlanCopy
from platform_core.billing.domain.plans import Plan
from platform_core.billing.domain.subscription import Subscription
from platform_core.identity.public import copy_subscription_tier
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.workspaces.public import Workspace, WorkspaceKind, copy_organization_plan

LEGACY_TIERS = {None: "free", Plan.TRIAL: "free", Plan.PRO: "pro", Plan.TEAM_PILOT: "team", Plan.TEAM: "team"}


class LegacyPlanCopy(ILegacyPlanCopy):
    def __init__(self, uow: SqlAlchemyUnitOfWork) -> None:
        self._uow = uow

    async def refresh(self, workspace: Workspace, subscription: Subscription) -> None:
        tier = LEGACY_TIERS[subscription.plan]
        if workspace.kind == WorkspaceKind.ORGANIZATION:
            await copy_organization_plan(workspace.id, tier, self._uow)
        else:
            await copy_subscription_tier(workspace.owner_user_id, tier, self._uow)
