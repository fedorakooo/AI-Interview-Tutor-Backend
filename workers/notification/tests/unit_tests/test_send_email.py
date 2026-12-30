from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from src.application.send_email import SendEmail
from src.domain.errors import DeliveryInProgressError, PermanentSendError, TemporarySendError

from tests.fakes import ADDRESS, LINK, FakeDeliveries, FakeSender, reset_request


@pytest.mark.parametrize("minutes_in_queue", [30, 31])
async def test_delayed_password_reset_is_skipped_at_or_after_expiry(minutes_in_queue: int) -> None:
    issued = datetime.now(UTC)
    request = reset_request(expires_at=issued + timedelta(minutes=30))
    deliveries, sender = FakeDeliveries(), FakeSender()
    with patch("src.application.send_email.datetime") as clock:
        clock.now.return_value = issued + timedelta(minutes=minutes_in_queue)
        await SendEmail(deliveries, sender)(request, is_last_attempt=False)
    assert sender.calls == 0
    assert deliveries.states[request.message_id] == ("failed", 1, "Expired")


async def test_retry_uses_the_original_deadline() -> None:
    issued = datetime.now(UTC)
    request = reset_request(expires_at=issued + timedelta(minutes=30))
    deliveries, sender = FakeDeliveries(), FakeSender(TemporarySendError("Throttling"))
    send_email = SendEmail(deliveries, sender)
    with patch("src.application.send_email.datetime") as clock:
        clock.now.return_value = issued + timedelta(minutes=29)
        with pytest.raises(TemporarySendError):
            await send_email(request, is_last_attempt=False)
        clock.now.return_value = issued + timedelta(minutes=31)
        await send_email(request, is_last_attempt=False)
    assert sender.calls == 1
    assert deliveries.states[request.message_id] == ("failed", 2, "Expired")


async def test_repeated_request_is_sent_once() -> None:
    deliveries, sender, request = FakeDeliveries(), FakeSender(), reset_request()
    send_email = SendEmail(deliveries, sender)
    for _ in range(2):
        await send_email(request, is_last_attempt=False)
    [(address, email)] = sender.sent
    assert address == ADDRESS and LINK in email.text
    assert deliveries.states[request.message_id] == ("sent", 1, None)


@pytest.mark.parametrize(
    ("error", "is_last_attempt", "status"),
    [
        (TemporarySendError("Throttling"), False, "retrying"),
        (TemporarySendError("Throttling"), True, "failed"),
        (PermanentSendError("MessageRejected"), False, "failed"),
    ],
)
async def test_failure_is_recorded_with_its_code(
    error: TemporarySendError | PermanentSendError, is_last_attempt: bool, status: str
) -> None:
    deliveries, request = FakeDeliveries(), reset_request()
    with pytest.raises(type(error)):
        await SendEmail(deliveries, FakeSender(error))(request, is_last_attempt=is_last_attempt)
    assert deliveries.states[request.message_id] == (status, 1, error.code)


async def test_email_of_another_worker_is_not_sent() -> None:
    deliveries, sender, request = FakeDeliveries(), FakeSender(), reset_request()
    await deliveries.start(request.message_id, request.template)
    with pytest.raises(DeliveryInProgressError):
        await SendEmail(deliveries, sender)(request, is_last_attempt=False)
    assert sender.calls == 0
