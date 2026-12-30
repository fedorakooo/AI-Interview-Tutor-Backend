from uuid import uuid4

from contracts.messaging.send_email import EmailCategory, EmailTemplate, SendEmailRequested
from pydantic import SecretStr

from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.platform.messaging.outbox import SqlAlchemyOutbox
from platform_core.workspaces.public import IInvitationSender, Invitation


class InvitationEmails(IInvitationSender):
    def __init__(self, queue: str, page_url: str) -> None:
        self._queue = queue
        self._page_url = page_url

    async def send(
        self, invitation: Invitation, workspace_name: str, token: SecretStr, uow: SqlAlchemyUnitOfWork
    ) -> None:
        email = SendEmailRequested(
            message_id=uuid4(),
            to=invitation.email,
            template=EmailTemplate.WORKSPACE_INVITATION,
            params={"workspace_name": workspace_name, "link": f"{self._page_url}?token={token.get_secret_value()}"},
            category=EmailCategory.SERVICE,
            expires_at=invitation.expires_at,
        )
        await SqlAlchemyOutbox(uow.session).add_task(
            self._queue, email, email.message_id, secret_expires_at=invitation.expires_at
        )
