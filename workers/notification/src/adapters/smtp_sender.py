import asyncio
import contextlib
import smtplib
import ssl
import time
from email.message import EmailMessage
from email.policy import SMTP as SMTP_POLICY
from email.utils import formatdate, make_msgid
from typing import Any

from src.config import SMTPSecurity, SMTPSettings
from src.domain.entities import Email
from src.domain.errors import PermanentSendError, SendError, TemporarySendError
from src.domain.interfaces import IEmailSender

# The server wants another login. RFC 4954 allows 530 as the answer to any command.
LOGIN_CODES = frozenset({530, 534, 535})


class _LimitedReplies:
    """Gives all answers of the server one common time. The timeout of smtplib starts again with every answer."""

    sock: Any

    def __init__(self, host: str, port: int, timeout: float, **options: Any) -> None:
        # The constructor of smtplib connects and reads the first answer.
        self._deadline = time.monotonic() + timeout
        super().__init__(host, port, timeout=timeout, **options)  # type: ignore[call-arg]

    def getreply(self) -> tuple[int, bytes]:
        if self.sock is not None:
            self.sock.settimeout(max(self._deadline - time.monotonic(), 0.001))
        return super().getreply()  # type: ignore[misc, no-any-return]


class _Connection(_LimitedReplies, smtplib.SMTP):
    pass


class _TlsConnection(_LimitedReplies, smtplib.SMTP_SSL):
    pass


class SMTPEmailSender(IEmailSender):
    """Opens a connection for every email, because the worker sends rarely and servers close idle connections."""

    def __init__(self, settings: SMTPSettings, tls: ssl.SSLContext | None = None) -> None:
        self._settings = settings
        self._tls = tls or ssl.create_default_context()

    async def send(self, to: str, email: Email) -> None:
        try:
            message = create_message(self._settings.sender_email, to, email)
            await asyncio.to_thread(self._send, to, message)
        except (OSError, ValueError) as error:
            # The answer of a server can quote the address or the login, so only its code goes on.
            raise classify(error) from None

    def _send(self, to: str, message: EmailMessage) -> None:
        connection = self._connect()
        try:
            if self._settings.security == SMTPSecurity.STARTTLS:
                # It raises when the server does not offer TLS, so the email never leaves in plain text.
                connection.starttls(context=self._tls)
            if self._settings.user:
                connection.login(self._settings.user, self._settings.password.get_secret_value())
            connection.send_message(message, to_addrs=[to])
            # The server has accepted the email. An error of the goodbye must not cause a second copy.
            with contextlib.suppress(OSError):
                connection.quit()
        finally:
            connection.close()

    def _connect(self) -> smtplib.SMTP:
        address = (self._settings.host, self._settings.actual_port, self._settings.timeout_seconds)
        if self._settings.security == SMTPSecurity.TLS:
            return _TlsConnection(*address, context=self._tls)
        return _Connection(*address)


def create_message(sender: str, to: str, email: Email) -> EmailMessage:
    """Raises ValueError when an address or the subject contains a line break."""
    message = EmailMessage(policy=SMTP_POLICY)
    message["From"] = sender
    message["To"] = to
    message["Subject"] = email.subject
    message["Date"] = formatdate()
    # The name of the container is not a part of the identifier.
    message["Message-ID"] = make_msgid(domain=sender.rpartition("@")[2].rstrip(">"))
    message.set_content(email.text)
    message.add_alternative(email.html, subtype="html")
    return message


def classify(error: Exception) -> SendError:
    """The class of the code tells whether a later attempt can help: 4xx is temporary and 5xx is permanent.

    A refused login or certificate is a fault of the settings and not of the email, so the email waits for the repair.
    """
    if isinstance(error, smtplib.SMTPAuthenticationError):
        return TemporarySendError(f"SMTP_{error.smtp_code}")
    if isinstance(error, smtplib.SMTPRecipientsRefused):
        code = next((item[0] for item in error.recipients.values()), 0)
        return _classify_code(code)
    if isinstance(error, smtplib.SMTPResponseException):
        return _classify_code(error.smtp_code)
    name = type(error).__name__
    # The rest needs a change of the settings or of the email: a server without TLS or login, or a wrong address.
    is_permanent = isinstance(error, smtplib.SMTPException | ValueError)
    is_certificate = isinstance(error, ssl.SSLCertVerificationError)
    if isinstance(error, smtplib.SMTPServerDisconnected) or is_certificate or not is_permanent:
        return TemporarySendError(name)
    return PermanentSendError(name)


def _classify_code(code: int) -> SendError:
    is_permanent = 500 <= code < 600 and code not in LOGIN_CODES
    return PermanentSendError(f"SMTP_{code}") if is_permanent else TemporarySendError(f"SMTP_{code}")
