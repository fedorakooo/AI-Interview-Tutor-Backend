from dataclasses import dataclass, field
from enum import StrEnum


class DeliveryStatus(StrEnum):
    SENDING = "sending"
    RETRYING = "retrying"
    SENT = "sent"
    FAILED = "failed"


@dataclass(frozen=True)
class Email:
    """A rendered email. It can hold a link with a token, so ``repr`` leaves the content out."""

    subject: str = field(repr=False)
    text: str = field(repr=False)
    html: str = field(repr=False)
