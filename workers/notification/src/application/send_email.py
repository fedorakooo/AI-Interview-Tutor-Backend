import logging
from datetime import UTC, datetime

from contracts.messaging.send_email import SendEmailRequested

from src.application.templates import render
from src.domain.errors import PermanentSendError, TemporarySendError
from src.domain.interfaces import IDeliveryRepository, IEmailSender

logger = logging.getLogger(__name__)


class SendEmail:
    """Sends one email and remembers the result, so a repeated request does not send it again.

    The provider and the journal cannot change together. If the worker stops after the provider accepted the email
    and before ``record_sent``, or the answer of the provider is lost, the next attempt sends a duplicate.
    """

    def __init__(self, deliveries: IDeliveryRepository, sender: IEmailSender) -> None:
        self._deliveries = deliveries
        self._sender = sender

    async def __call__(self, request: SendEmailRequested, *, is_last_attempt: bool) -> None:
        attempt = await self._deliveries.start(request.message_id, request.template)
        if attempt is None:
            logger.info("Skipped an email that was sent before message_id=%s", request.message_id)
            return
        # A reservation or a delayed retry can outlast the link. Acknowledge expired requests without dead-lettering.
        if request.expires_at is not None and request.expires_at <= datetime.now(UTC):
            await self._deliveries.record_failure(request.message_id, attempt, "Expired", will_retry=False)
            return
        try:
            await self._sender.send(request.to, render(request.template, request.params))
        except TemporarySendError as error:
            await self._deliveries.record_failure(
                request.message_id, attempt, error.code, will_retry=not is_last_attempt
            )
            raise
        except PermanentSendError as error:
            await self._deliveries.record_failure(request.message_id, attempt, error.code, will_retry=False)
            raise
        await self._deliveries.record_sent(request.message_id)
        logger.info(
            "Email sent message_id=%s template=%s category=%s attempt=%s",
            request.message_id,
            request.template,
            request.category,
            attempt,
        )
