import logging
from datetime import timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from aio_pika.abc import AbstractIncomingMessage
from contracts.messaging.delayed_retry import MESSAGE_LIFETIME, DelayedRetryPolicy, RejectedMessageError

POLICY = DelayedRetryPolicy("orders", delays=(timedelta(seconds=1), timedelta(seconds=5)))


def incoming(**headers: Any) -> MagicMock:
    message = MagicMock(spec=AbstractIncomingMessage)
    message.configure_mock(
        body=b"{}", headers=headers, content_type="application/json", correlation_id="c", message_id="m", type="t"
    )
    return message


async def process(message: MagicMock, error: Exception | None = None) -> list[tuple[str, dict[str, Any]]]:
    """Process the message and return the queue and headers of every copy that was published."""
    channel = AsyncMock()
    await POLICY.process(channel, message, AsyncMock(side_effect=error))
    calls = channel.default_exchange.publish.await_args_list
    return [(call.kwargs["routing_key"], dict(call.args[0].headers)) for call in calls]


async def test_success_only_acknowledges() -> None:
    message = incoming()
    assert await process(message) == []
    message.ack.assert_awaited_once()


@pytest.mark.parametrize(
    ("retry_count", "queue"), [(0, "orders.retry.1000ms"), (1, "orders.retry.5000ms"), (2, "orders.dlq")]
)
async def test_failure_waits_longer_each_time_and_then_goes_to_the_dlq(retry_count: int, queue: str) -> None:
    message = incoming(**{"x-retry-count": retry_count})
    [(target, headers)] = await process(message, ValueError("boom"))
    assert target == queue
    assert headers["x-retry-count"] == min(retry_count + 1, 2)
    message.ack.assert_awaited_once()


async def test_rejected_message_goes_to_the_dlq_at_once() -> None:
    [(target, headers)] = await process(incoming(), RejectedMessageError("invalid_format"))
    assert target == "orders.dlq"
    assert headers == {"x-dead-letter-reason": "invalid_format", "x-original-queue": "orders", "x-retry-count": 0}


@pytest.mark.parametrize("policy", [POLICY, DelayedRetryPolicy("orders", message_ttl=timedelta(days=7))])
async def test_dead_letter_carries_its_own_lifetime(policy: DelayedRetryPolicy) -> None:
    channel = AsyncMock()
    await policy.process(channel, incoming(), AsyncMock(side_effect=RejectedMessageError("invalid_format")))
    [dead] = (call.args[0] for call in channel.default_exchange.publish.await_args_list)
    assert dead.expiration == MESSAGE_LIFETIME
    assert MESSAGE_LIFETIME == timedelta(days=7)


async def test_copy_keeps_the_headers_of_the_publisher() -> None:
    [(_, headers)] = await process(incoming(traceparent="00-1", **{"x-death": []}), ValueError("boom"))
    assert headers == {"traceparent": "00-1", "x-retry-count": 1}


async def test_message_is_not_acknowledged_when_its_copy_was_not_stored() -> None:
    channel, message = AsyncMock(), incoming()
    channel.default_exchange.publish.side_effect = ConnectionError
    with pytest.raises(ConnectionError):
        await POLICY.process(channel, message, AsyncMock(side_effect=ValueError))
    message.ack.assert_not_awaited()


async def test_error_text_is_not_logged(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO):
        await process(incoming(), ValueError("robin@example.com"))
    assert "ValueError" in caplog.text
    assert "robin@example.com" not in caplog.text


def test_more_than_three_retries_are_refused() -> None:
    with pytest.raises(ValueError, match="At most 3"):
        DelayedRetryPolicy("orders", delays=[timedelta(seconds=1)] * 4)


@pytest.mark.parametrize("error", [ValueError(), RejectedMessageError("invalid")])
async def test_missing_confirm_never_acknowledges_original(error: Exception) -> None:
    channel, message = AsyncMock(), incoming()
    channel.default_exchange.publish.return_value = None
    with pytest.raises(ConnectionError):
        await POLICY.process(channel, message, AsyncMock(side_effect=error))
    message.ack.assert_not_awaited()


async def test_old_dead_letter_waits_for_a_bounded_mandatory_confirm() -> None:
    channel, message = AsyncMock(), incoming()
    message.expiration = None
    channel.declare_queue.return_value.get.side_effect = [message, None]
    channel.default_exchange.publish.side_effect = TimeoutError
    with pytest.raises(TimeoutError):
        await POLICY.declare(channel)
    assert channel.default_exchange.publish.await_args.kwargs == {
        "routing_key": "orders.dlq",
        "mandatory": True,
        "timeout": 10,
    }
    message.ack.assert_not_awaited()
