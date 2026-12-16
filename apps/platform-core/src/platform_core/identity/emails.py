from datetime import UTC, datetime, timedelta
from uuid import uuid4

from shared_models.messaging.send_email import EmailCategory, EmailTemplate, SendEmailRequested

from platform_core.config import FrontendSettings, RabbitMQSettings
from platform_core.identity.entities import User
from platform_core.identity.tokens import LINK_LIFETIME_MINUTES, LinkType, TokenService
from platform_core.platform.messaging.interfaces import IOutbox


class AccountEmails:
    """Stores security emails in the transaction of the caller. No setting of the user can stop them."""

    def __init__(self, tokens: TokenService, frontend: FrontendSettings, queues: RabbitMQSettings) -> None:
        self._tokens = tokens
        self._frontend = frontend
        self._queue = queues.send_email_queue_name

    async def send_verification(self, outbox: IOutbox, user: User) -> None:
        page = self._frontend.verify_email_url
        await self._send(outbox, user, EmailTemplate.EMAIL_VERIFICATION, LinkType.EMAIL_VERIFY, page)

    async def send_password_reset(self, outbox: IOutbox, user: User) -> None:
        page = self._frontend.reset_password_url
        await self._send(outbox, user, EmailTemplate.PASSWORD_RESET, LinkType.PASSWORD_RESET, page)

    async def _send(self, outbox: IOutbox, user: User, template: EmailTemplate, link_type: LinkType, page: str) -> None:
        expires_at = datetime.now(UTC) + timedelta(minutes=LINK_LIFETIME_MINUTES[link_type])
        email = SendEmailRequested(
            message_id=uuid4(),
            to=user.email,
            template=template,
            params={"link": f"{page}?token={self._tokens.issue_link(user, link_type)}"},
            category=EmailCategory.SECURITY,
        )
        await outbox.add_task(self._queue, email, email.message_id, secret_expires_at=expires_at)
