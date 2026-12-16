from datetime import UTC, datetime
from uuid import uuid4

from shared_models.messaging.notifications import VerifyEmailMessage
from shared_models.messaging.reset_password import ResetPasswordMessage

from platform_core.config import FrontendSettings, RabbitMQSettings
from platform_core.identity.entities import User
from platform_core.identity.tokens import LinkType, TokenService
from platform_core.platform.messaging.interfaces import IOutbox


class AccountEmails:
    """Stores emails in the transaction of the caller. Their links are secrets, so the outbox erases them."""

    def __init__(self, tokens: TokenService, frontend: FrontendSettings, queues: RabbitMQSettings) -> None:
        self._tokens = tokens
        self._frontend = frontend
        self._queues = queues

    async def send_verification(self, outbox: IOutbox, user: User) -> None:
        token = self._tokens.issue_link(user, LinkType.EMAIL_VERIFY)
        message = VerifyEmailMessage(
            user_id=str(user.id),
            email=user.email,
            subject="Verify your email",
            body=f"Click the link to verify your email: {self._frontend.verify_email_url}?token={token}",
            published_at=datetime.now(UTC).isoformat(),
        )
        await outbox.add_task(self._queues.email_verify_queue_name, message, uuid4(), is_sensitive=True)

    async def send_password_reset(self, outbox: IOutbox, user: User) -> None:
        token = self._tokens.issue_link(user, LinkType.PASSWORD_RESET)
        message = ResetPasswordMessage(
            user_id=user.id,
            email=user.email,
            subject="Password Reset Request",
            body=f"Click the link to reset your password: {self._frontend.reset_password_url}?token={token}",
            published_at=datetime.now(UTC),
        )
        await outbox.add_task(self._queues.reset_password_queue_name, message, uuid4(), is_sensitive=True)
