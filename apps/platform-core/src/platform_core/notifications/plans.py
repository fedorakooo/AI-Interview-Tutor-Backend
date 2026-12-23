from datetime import UTC

from shared_models.messaging.send_email import EmailTemplate

from platform_core.billing.public import EndingPlan, IPlanNotifier, UsagePeriod
from platform_core.notifications.workspace_emails import WorkspaceEmails
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork


class PlanEmails(IPlanNotifier):
    """Writes to the owner and the admins. No setting of the recipient covers these emails, so none is checked."""

    def __init__(self, queue: str, page_url: str) -> None:
        self._emails = WorkspaceEmails(queue)
        self._page_url = page_url

    async def interviews_used(self, period: UsagePeriod, percent: int, uow: SqlAlchemyUnitOfWork) -> None:
        params = {"percent": str(percent), "link": self._page_url}
        await self._emails.send_to_managers(
            period.workspace_id, EmailTemplate.INTERVIEW_POOL_USED, params, uow, key=f"{period.id}:{percent}"
        )

    async def plan_ends_soon(self, plan: EndingPlan, uow: SqlAlchemyUnitOfWork) -> None:
        end = plan.ends_at.astimezone(UTC)
        params = {"expires_on": f"{end.day} {end:%B %Y}", "link": self._page_url}
        await self._emails.send_to_managers(
            plan.workspace_id, EmailTemplate.PLAN_EXPIRING, params, uow, key=end.isoformat()
        )
