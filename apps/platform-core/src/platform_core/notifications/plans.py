from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid5

from shared_models.messaging.send_email import EmailCategory, EmailTemplate, SendEmailRequested

from platform_core.billing.public import EndingPlan, IPlanNotifier, UsagePeriod
from platform_core.identity.public import get_accounts
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.platform.messaging.outbox import SqlAlchemyOutbox
from platform_core.workspaces.public import (
    WorkspaceNotFoundError,
    WorkspaceRole,
    get_active_member_ids,
    get_open_workspace,
)

# The body holds an address, so a message that nobody could publish must not stay.
EMAIL_LIFETIME = timedelta(days=1)
PLAN_MANAGERS = (WorkspaceRole.OWNER, WorkspaceRole.ADMIN)


class PlanEmails(IPlanNotifier):
    """Writes to the owner and the admins. No setting of the recipient covers these emails, so none is checked."""

    def __init__(self, queue: str, page_url: str) -> None:
        self._queue = queue
        self._page_url = page_url

    async def interviews_used(self, period: UsagePeriod, percent: int, uow: SqlAlchemyUnitOfWork) -> None:
        params = {"percent": str(percent)}
        key = f"{period.id}:{percent}"
        await self._send(period.workspace_id, EmailTemplate.INTERVIEW_POOL_USED, params, uow, key=key)

    async def plan_ends_soon(self, plan: EndingPlan, uow: SqlAlchemyUnitOfWork) -> None:
        end = plan.ends_at.astimezone(UTC)
        params = {"expires_on": f"{end.day} {end:%B %Y}"}
        await self._send(plan.workspace_id, EmailTemplate.PLAN_EXPIRING, params, uow, key=end.isoformat())

    async def _send(
        self,
        workspace_id: UUID,
        template: EmailTemplate,
        params: dict[str, str],
        uow: SqlAlchemyUnitOfWork,
        *,
        key: str,
    ) -> None:
        """``key`` names the occasion, so a repeated message gets the same id and is stored once."""
        try:
            workspace = await get_open_workspace(workspace_id, uow)
        except WorkspaceNotFoundError:
            return
        accounts = await get_accounts(await get_active_member_ids(workspace_id, uow, PLAN_MANAGERS), uow)
        outbox, expires_at = SqlAlchemyOutbox(uow.session), datetime.now(UTC) + EMAIL_LIFETIME
        for account in accounts.values():
            # An address that is not verified can belong to another person.
            if account.is_blocked or not account.is_email_verified:
                continue
            email = SendEmailRequested(
                message_id=uuid5(workspace_id, f"{template}:{key}:{account.id}"),
                to=account.email,
                template=template,
                params={**params, "workspace_name": workspace.name, "link": self._page_url},
                category=EmailCategory.SERVICE,
            )
            await outbox.add_task(self._queue, email, email.message_id, secret_expires_at=expires_at)
