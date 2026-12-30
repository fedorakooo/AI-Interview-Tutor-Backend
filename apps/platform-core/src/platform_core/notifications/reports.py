from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode
from uuid import uuid5

from contracts.messaging.send_email import EmailCategory, EmailTemplate, SendEmailRequested

from platform_core.assessment.public import Assessment, IReportNotifier
from platform_core.identity.public import get_account
from platform_core.notifications.preferences import get_preferences
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.platform.messaging.outbox import SqlAlchemyOutbox
from platform_core.workspaces.public import WorkspaceNotFoundError, get_active_member_ids, get_open_workspace

# The body holds an address, so a message that nobody could publish must not stay.
EMAIL_LIFETIME = timedelta(days=1)


class ReportEmails(IReportNotifier):
    """The email holds only a link. The scores are for the person who signs in."""

    def __init__(self, queue: str, page_url: str) -> None:
        self._queue = queue
        self._page_url = page_url

    async def report_ready(self, assessment: Assessment, uow: SqlAlchemyUnitOfWork) -> None:
        user_id, workspace_id = assessment.user_id, assessment.workspace_id
        if user_id is None:
            return
        try:
            await get_open_workspace(workspace_id, uow)
        except WorkspaceNotFoundError:
            return
        account = await get_account(user_id, uow)
        # An address that is not verified can belong to another person.
        if account is None or account.is_blocked or not account.is_email_verified:
            return
        if user_id not in await get_active_member_ids(workspace_id, uow):
            return
        if not (await get_preferences([user_id], uow.session))[user_id].email_interview_complete:
            return
        query = urlencode({"workspace_id": workspace_id, "session_id": assessment.session_id})
        expires_at = datetime.now(UTC) + EMAIL_LIFETIME
        email = SendEmailRequested(
            message_id=uuid5(assessment.id, "report_ready"),
            to=account.email,
            template=EmailTemplate.REPORT_READY,
            params={"link": f"{self._page_url}?{query}"},
            category=EmailCategory.NOTIFICATION,
            expires_at=expires_at,
        )
        await SqlAlchemyOutbox(uow.session).add_task(self._queue, email, email.message_id, secret_expires_at=expires_at)
