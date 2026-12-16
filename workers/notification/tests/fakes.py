from typing import Any
from uuid import UUID, uuid4

from shared_models.messaging.send_email import SendEmailRequested
from src.domain.entities import Email
from src.domain.errors import DeliveryInProgressError
from src.domain.interfaces import IDeliveryRepository, IEmailSender

ADDRESS = "robin@example.com"
SECRET = "secret-token"
LINK = f"https://example.com/reset?token={SECRET}"


def reset_request(**changes: Any) -> SendEmailRequested:
    fields = {
        "message_id": uuid4(),
        "to": ADDRESS,
        "template": "password_reset",
        "params": {"link": LINK},
        "category": "security",
    }
    return SendEmailRequested.model_validate({**fields, **changes})


class FakeSender(IEmailSender):
    """Raises the given errors one after another and then accepts every email."""

    def __init__(self, *errors: Exception) -> None:
        self.errors = list(errors)
        self.calls = 0
        self.sent: list[tuple[str, Email]] = []

    async def send(self, to: str, email: Email) -> None:
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)
        self.sent.append((to, email))


class FakeDeliveries(IDeliveryRepository):
    def __init__(self) -> None:
        self.states: dict[UUID, tuple[str, int, str | None]] = {}

    async def start(self, message_id: UUID, template: str) -> int | None:
        status, attempts, _ = self.states.get(message_id, ("new", 0, None))
        if status == "sent":
            return None
        if status == "sending":
            raise DeliveryInProgressError()
        self.states[message_id] = ("sending", attempts + 1, None)
        return attempts + 1

    async def record_sent(self, message_id: UUID) -> None:
        self.states[message_id] = ("sent", self.states[message_id][1], None)

    async def record_failure(self, message_id: UUID, attempt: int, error_code: str, *, will_retry: bool) -> None:
        self.states[message_id] = ("retrying" if will_retry else "failed", attempt, error_code)
