class SendError(Exception):
    """The provider did not accept the email. ``code`` is safe to store and to log: it never quotes the email."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class TemporarySendError(SendError):
    """A later attempt can succeed."""


class PermanentSendError(SendError):
    """The same email will be refused again."""


class DeliveryInProgressError(Exception):
    """Another worker is sending the email, or stopped while it did."""
