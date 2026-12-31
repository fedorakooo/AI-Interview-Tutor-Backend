import asyncio
import logging
import signal
from collections.abc import Callable
from contextlib import nullcontext
from unittest.mock import Mock

import pytest
from src.adapters.email_consumer import EmailConsumer
from src.adapters.ses_sender import SESEmailSender
from src.adapters.smtp_sender import SMTPEmailSender
from src.application.send_email import SendEmail
from src.config import Settings
from src.main import configure_logging, create_sender, main


def test_debug_level_does_not_reach_the_libraries_that_log_content() -> None:
    root = logging.getLogger()
    level = root.level
    try:
        root.setLevel("DEBUG")
        configure_logging("DEBUG")
        for name in ("aio_pika", "aiormq.connection", "botocore.endpoint", "boto3", "urllib3.connectionpool"):
            assert not logging.getLogger(name).isEnabledFor(logging.INFO), name
    finally:
        root.setLevel(level)


@pytest.fixture
def required(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    for name in ("RABBITMQ_USER", "RABBITMQ_PASSWORD", "POSTGRES_PASSWORD", "POSTGRES_NAME"):
        monkeypatch.setenv(name, "x")
    monkeypatch.delenv("EMAIL_PROVIDER", raising=False)
    return monkeypatch


def test_ses_is_the_default(required: pytest.MonkeyPatch) -> None:
    for name in ("AWS_ACCESS_KEY", "AWS_SECRET_ACCESS_KEY", "SENDER_EMAIL"):
        required.setenv(f"SES_{name}", "x")
    required.setenv("SES_AWS_REGION", "us-east-1")
    assert isinstance(create_sender(Settings().email_provider), SESEmailSender)


def test_smtp_needs_no_settings_of_ses(required: pytest.MonkeyPatch) -> None:
    for name, value in {"EMAIL_PROVIDER": "smtp", "SMTP_HOST": "mail", "SMTP_SENDER_EMAIL": "x@example.com"}.items():
        required.setenv(name, value)
    for name in ("AWS_ACCESS_KEY", "AWS_SECRET_ACCESS_KEY", "SENDER_EMAIL", "AWS_REGION"):
        required.delenv(f"SES_{name}", raising=False)
    assert isinstance(create_sender(Settings().email_provider), SMTPEmailSender)


@pytest.fixture
async def handlers(required: pytest.MonkeyPatch) -> dict[signal.Signals, Callable[[], None]]:
    registered: dict[signal.Signals, Callable[[], None]] = {}
    loop = asyncio.get_running_loop()
    required.setattr(loop, "add_signal_handler", registered.__setitem__)
    required.setattr(loop, "remove_signal_handler", registered.pop)
    required.setattr("src.main.create_pool", lambda settings: nullcontext())
    required.setattr("src.main.create_sender", lambda provider: Mock())
    return registered


@pytest.mark.parametrize("shutdown", ["signal", "cancel", "failure", "exit"])
async def test_worker_stops_consumer_before_returning(
    required: pytest.MonkeyPatch, handlers: dict[signal.Signals, Callable[[], None]], shutdown: str
) -> None:
    started = asyncio.Event()
    finished = asyncio.Event()

    async def consume(self: EmailConsumer) -> None:
        started.set()
        try:
            if shutdown == "failure":
                raise RuntimeError("consumer failed")
            if shutdown != "exit":
                await asyncio.Event().wait()
        finally:
            finished.set()

    required.setattr(EmailConsumer, "run", consume)
    async with asyncio.timeout(2):
        worker = asyncio.create_task(main(Settings()))
        await started.wait()
        if shutdown == "cancel":
            worker.cancel()
            with pytest.raises(asyncio.CancelledError):
                await worker
        elif shutdown in {"failure", "exit"}:
            with pytest.raises(RuntimeError, match="consumer failed|consumer exited unexpectedly"):
                await worker
        else:
            handlers[signal.SIGTERM]()
            handlers[signal.SIGINT]()
            await worker
        assert finished.is_set()
        assert not handlers


async def test_shutdown_cancels_stalled_delivery_after_grace_period(required: pytest.MonkeyPatch) -> None:
    consumer = EmailConsumer(Settings().rabbitmq, Mock(spec=SendEmail))
    started = asyncio.Event()

    async def stalled_delivery() -> None:
        async with consumer._is_busy:
            started.set()
            await asyncio.Event().wait()

    task = asyncio.create_task(stalled_delivery())
    await started.wait()
    async with asyncio.timeout(2):
        await consumer.stop(task, grace_seconds=0)
    assert task.cancelled()
