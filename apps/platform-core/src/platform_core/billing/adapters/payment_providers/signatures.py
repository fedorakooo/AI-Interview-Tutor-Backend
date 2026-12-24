"""The signature scheme ``v1`` of Stripe: https://docs.stripe.com/webhooks#verify-manually"""

import hashlib
import hmac
from datetime import datetime, timedelta

from platform_core.billing.domain.errors import InvalidWebhookError

SIGNATURE_HEADER = "stripe-signature"
TOLERANCE = timedelta(minutes=5)


def sign(body: bytes, secret: str, moment: datetime) -> str:
    timestamp = str(int(moment.timestamp()))
    return f"t={timestamp},v1={_digest(body, secret, timestamp)}"


def check_signature(body: bytes, header: str | None, secret: str, now: datetime) -> None:
    """The header has one ``v1`` for every active secret of the endpoint. Entries such as ``v0`` prove nothing."""
    entries = [entry.strip().partition("=") for entry in (header or "").split(",")]
    timestamp = next((value for name, _, value in entries if name == "t"), "")
    signatures = [value for name, _, value in entries if name == "v1"]
    if not timestamp.isascii() or not timestamp.isdigit() or len(timestamp) > 12:
        raise InvalidWebhookError()
    expected = _digest(body, secret, timestamp)
    if not any(hmac.compare_digest(expected.encode(), item.encode()) for item in signatures):
        raise InvalidWebhookError()
    if abs(now.timestamp() - int(timestamp)) > TOLERANCE.total_seconds():
        raise InvalidWebhookError()


def _digest(body: bytes, secret: str, timestamp: str) -> str:
    return hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()
