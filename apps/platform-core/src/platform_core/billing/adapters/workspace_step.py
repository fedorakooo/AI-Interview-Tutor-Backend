from datetime import UTC, datetime
from uuid import UUID

from platform_core.billing.adapters.unit_of_work import BillingUnitOfWork
from platform_core.billing.domain.subscription import Subscription
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.workspaces.public import Invitation, IWorkspaceStep, Workspace, WorkspaceKind, count_seats


class BillingWorkspaceStep(IWorkspaceStep):
    """Gives every workspace its subscription and keeps the taken seats within the plan.

    Workspaces holds the lock of the workspace, so the seats cannot change between the count and the commit.
    """

    async def workspace_created(self, workspace: Workspace, uow: SqlAlchemyUnitOfWork) -> None:
        if workspace.kind == WorkspaceKind.PERSONAL:
            subscription = Subscription.trial(workspace.id, workspace.created_at)
        else:
            subscription = Subscription(workspace.id)
        await BillingUnitOfWork.sharing(uow).subscriptions.add(subscription)

    async def workspace_closed(self, workspace_id: UUID, user_id: UUID, uow: SqlAlchemyUnitOfWork) -> None:
        await BillingUnitOfWork.sharing(uow).plan_requests.cancel_open(workspace_id, user_id, datetime.now(UTC))

    async def invitation_created(self, invitation: Invitation, uow: SqlAlchemyUnitOfWork) -> None:
        subscription = await BillingUnitOfWork.sharing(uow).subscriptions.get(invitation.workspace_id)
        subscription.check_invitation(await count_seats(invitation.workspace_id, uow), datetime.now(UTC))

    async def member_joined(self, workspace_id: UUID, user_id: UUID, uow: SqlAlchemyUnitOfWork) -> None:
        """The invitation took the seat before, so a plan that ended since then does not matter."""

    async def member_added(self, workspace_id: UUID, user_id: UUID, uow: SqlAlchemyUnitOfWork) -> None:
        subscription = await BillingUnitOfWork.sharing(uow).subscriptions.get(workspace_id)
        subscription.check_direct_member(await count_seats(workspace_id, uow), datetime.now(UTC))

    async def member_left(self, workspace_id: UUID, user_id: UUID, uow: SqlAlchemyUnitOfWork) -> None:
        """The seat is free at once, because the count includes only active members."""
