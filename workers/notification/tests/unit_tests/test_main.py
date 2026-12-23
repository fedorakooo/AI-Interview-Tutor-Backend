import logging

import pytest
from src.adapters.ses_sender import SESEmailSender
from src.adapters.smtp_sender import SMTPEmailSender
from src.config import Settings
from src.main import configure_logging, create_sender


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
