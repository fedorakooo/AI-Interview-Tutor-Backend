from datetime import UTC, datetime, timedelta
from uuid import uuid4, uuid5

from contracts.messaging.send_email import EmailCategory, EmailTemplate, SendEmailRequested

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

    async def send_deletion_notice(self, outbox: IOutbox, user: User, deletes_at: datetime) -> None:
        """``deletes_at`` limits the message too: a later one would come after the deletion."""
        email = SendEmailRequested(
            message_id=uuid5(user.id, f"account_deletion_scheduled:{deletes_at.isoformat()}"),
            to=user.email,
            template=EmailTemplate.ACCOUNT_DELETION_SCHEDULED,
            expires_at=deletes_at,
            params={"deletes_on": f"{deletes_at.day} {deletes_at:%B %Y}", "link": self._frontend.sign_in_url},
            category=EmailCategory.SECURITY,
        )
        await outbox.add_task(self._queue, email, email.message_id, secret_expires_at=deletes_at)

    async def _send(self, outbox: IOutbox, user: User, template: EmailTemplate, link_type: LinkType, page: str) -> None:
        # JWT expiration has second precision. The delivery window must not extend past it.
        expires_at = datetime.now(UTC).replace(microsecond=0) + timedelta(minutes=LINK_LIFETIME_MINUTES[link_type])
        email = SendEmailRequested(
            message_id=uuid4(),
            to=user.email,
            template=template,
            expires_at=expires_at,
            params={"link": f"{page}?token={self._tokens.issue_link(user, link_type)}"},
            category=EmailCategory.SECURITY,
        )
        await outbox.add_task(self._queue, email, email.message_id, secret_expires_at=expires_at)
