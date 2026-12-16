from abc import ABC, abstractmethod
from uuid import UUID

from src.domain.entities import Email


class IDeliveryRepository(ABC):
    """The journal of deliveries. It never receives the address, the parameters or the text of an email."""

    @abstractmethod
    async def start(self, message_id: UUID, template: str) -> int | None:
        """Reserve the delivery and return the number of the attempt, or None when the email was sent before.

        Raises ``DeliveryInProgressError`` while the reservation of another attempt is valid.
        """

    @abstractmethod
    async def record_sent(self, message_id: UUID) -> None: ...

    @abstractmethod
    async def record_failure(self, message_id: UUID, attempt: int, error_code: str, *, will_retry: bool) -> None:
        """Has no effect when a newer attempt has taken over the delivery."""


class IEmailSender(ABC):
    @abstractmethod
    async def send(self, to: str, email: Email) -> None:
        """Return after the provider accepted the email. Raises ``SendError`` otherwise."""
