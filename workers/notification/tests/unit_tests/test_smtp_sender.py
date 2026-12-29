import email
import email.policy
import time
import traceback
from typing import Any

import pytest
from pydantic import ValidationError
from src.adapters.smtp_sender import SMTPEmailSender
from src.config import SMTPSecurity, SMTPSettings
from src.domain.entities import Email
from src.domain.errors import PermanentSendError, SendError, TemporarySendError

from tests.fakes import ADDRESS, SECRET
from tests.smtp_server import SMTPServer, create_contexts, running

EMAIL = Email("Приглашение", f"Text with {SECRET}", f"<p>{SECRET}</p>")
PASSWORD = "mail-password"


def sender(server: SMTPServer, *, is_trusted: bool = True, **changes: Any) -> SMTPEmailSender:
    options = {"user": "robot", "password": PASSWORD, "sender_email": "Tutor <noreply@example.com>", **changes}
    # Windows tries ::1 first for "localhost" and loses a second, which is the whole timeout of some tests.
    settings = SMTPSettings(host="127.0.0.1", port=server.port, **options)
    return SMTPEmailSender(settings, create_contexts()[1] if is_trusted else None)


@pytest.fixture(autouse=True)
def no_settings_of_the_machine(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in SMTPSettings.model_fields:
        monkeypatch.delenv(f"SMTP_{name.upper()}", raising=False)


async def test_starttls_protects_the_login_and_both_bodies_arrive() -> None:
    with running(SMTPServer()) as server:
        await sender(server).send(ADDRESS, EMAIL)
    assert (server.secured["STARTTLS"], server.secured["AUTH"], server.secured["MAIL"]) == (False, True, True)
    assert any(item.startswith("mail FROM:<noreply@example.com>") for item in server.commands)
    [content] = server.messages
    message = email.message_from_bytes(content, policy=email.policy.default)
    assert (message["To"], message["Subject"]) == (ADDRESS, EMAIL.subject)
    assert message["From"] == "Tutor <noreply@example.com>" and message["Date"]
    assert message["Message-ID"].endswith("@example.com>")
    parts = {part.get_content_type(): part.get_content().strip() for part in message.iter_parts()}
    assert parts == {"text/plain": EMAIL.text, "text/html": EMAIL.html}


async def test_tls_from_the_first_byte() -> None:
    with running(SMTPServer(is_tls=True, offers=("AUTH PLAIN",))) as server:
        await sender(server, security=SMTPSecurity.TLS).send(ADDRESS, EMAIL)
    assert len(server.messages) == 1 and server.secured["AUTH"]


async def test_relay_without_tls_and_login() -> None:
    with running(SMTPServer(offers=())) as server:
        await sender(server, security=SMTPSecurity.NONE, user="", password="").send(ADDRESS, EMAIL)
    assert len(server.messages) == 1 and "AUTH" not in server.secured


async def test_server_without_tls_gets_neither_the_password_nor_the_email() -> None:
    with running(SMTPServer(offers=("AUTH PLAIN",))) as server:
        with pytest.raises(PermanentSendError) as caught:
            await sender(server).send(ADDRESS, EMAIL)
    assert caught.value.code == "SMTPNotSupportedError"
    assert not {"AUTH", "MAIL", "DATA"} & server.secured.keys()


@pytest.mark.parametrize("security", [SMTPSecurity.STARTTLS, SMTPSecurity.TLS])
async def test_unknown_certificate_is_refused(security: SMTPSecurity) -> None:
    with running(SMTPServer(is_tls=security == SMTPSecurity.TLS)) as server:
        with pytest.raises(TemporarySendError) as caught:
            await sender(server, is_trusted=False, security=security).send(ADDRESS, EMAIL)
    assert caught.value.code == "SSLCertVerificationError"
    assert "AUTH" not in server.secured


@pytest.mark.parametrize(
    ("command", "answer", "error_type", "code"),
    [
        ("CONNECT", "421 too busy", TemporarySendError, "SMTP_421"),
        ("AUTH", "535 wrong login", TemporarySendError, "SMTP_535"),
        ("AUTH", "534 mechanism is too weak", TemporarySendError, "SMTP_534"),
        ("AUTH", "530 login first", TemporarySendError, "SMTP_530"),
        ("AUTH", "550 account is disabled", TemporarySendError, "SMTP_550"),
        ("MAIL", "530 login first", TemporarySendError, "SMTP_530"),
        ("RCPT", "530 login first", TemporarySendError, "SMTP_530"),
        ("AUTH", "454 try later", TemporarySendError, "SMTP_454"),
        ("MAIL", "550 sender refused", PermanentSendError, "SMTP_550"),
        ("RCPT", "450 greylisted", TemporarySendError, "SMTP_450"),
        ("RCPT", "550 unknown", PermanentSendError, "SMTP_550"),
        ("DATA", "451 try later", TemporarySendError, "SMTP_451"),
        ("CONTENT", "554 spam", PermanentSendError, "SMTP_554"),
    ],
)
async def test_answer_is_classified_and_its_text_is_dropped(
    command: str, answer: str, error_type: type[SendError], code: str
) -> None:
    with running(SMTPServer(answers={command: f"{answer} {ADDRESS} {SECRET}"})) as server:
        with pytest.raises(SendError) as caught:
            await sender(server).send(ADDRESS, EMAIL)
    assert type(caught.value) is error_type and caught.value.code == code
    text = "".join(traceback.format_exception(caught.value))
    assert not any(secret in text for secret in (ADDRESS, SECRET, PASSWORD))


async def test_unreachable_server_is_temporary() -> None:
    with pytest.raises(TemporarySendError) as caught:
        await sender(SMTPServer(port=1)).send(ADDRESS, EMAIL)
    assert caught.value.code == "ConnectionRefusedError"


@pytest.mark.parametrize("command", ["EHLO", "RCPT"])
async def test_silent_server_ends_with_the_common_timeout(command: str) -> None:
    with running(SMTPServer(silent_after=command)) as server:
        started = time.monotonic()
        with pytest.raises(TemporarySendError):
            await sender(server, timeout_seconds=0.5).send(ADDRESS, EMAIL)
        assert time.monotonic() - started < 2


@pytest.mark.parametrize("server", [SMTPServer(answers={"QUIT": "500 no"}), SMTPServer(silent_after="QUIT")])
async def test_accepted_email_stays_sent_after_a_failed_goodbye(server: SMTPServer) -> None:
    with running(server):
        await sender(server, timeout_seconds=1).send(ADDRESS, EMAIL)
    assert len(server.messages) == 1


async def test_line_break_in_an_address_is_refused_without_a_connection() -> None:
    with running(SMTPServer()) as server:
        with pytest.raises(PermanentSendError) as caught:
            await sender(server).send(f"{ADDRESS}\r\nBcc: other@example.com", EMAIL)
    assert caught.value.code == "ValueError" and not server.commands


async def test_list_of_addresses_never_reaches_several_people() -> None:
    with running(SMTPServer()) as server:
        await sender(server).send(f"{ADDRESS}, other@example.com", EMAIL)
    assert sum(item.lower().startswith("rcpt") for item in server.commands) == 1


@pytest.mark.parametrize(
    "options",
    [
        {"user": "robot"},
        {"password": PASSWORD},
        {"user": "robot", "password": PASSWORD, "security": "none"},
        {"timeout_seconds": 60},
    ],
)
def test_wrong_settings_are_refused_without_the_password(options: dict[str, Any]) -> None:
    with pytest.raises(ValidationError) as caught:
        SMTPSettings(**{"host": "mail.example.com", "sender_email": "noreply@example.com", **options})
    assert PASSWORD not in str(caught.value)


@pytest.mark.parametrize(("security", "port"), [("starttls", 587), ("tls", 465), ("none", 25)])
def test_port_follows_the_security(security: str, port: int) -> None:
    settings = SMTPSettings(host="mail.example.com", sender_email="noreply@example.com", security=security)
    assert settings.actual_port == port
