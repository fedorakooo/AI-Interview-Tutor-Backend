from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Collection, Mapping
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from platform_core.billing.domain.packs import PackOffer, PackPayment
from platform_core.billing.domain.payments import (
    PaidSubscription,
    PaymentCheckout,
    PaymentCustomer,
    PaymentDispute,
    PaymentEvent,
    PaymentIssue,
    PaymentIssueKind,
    ProviderSubscription,
)
from platform_core.billing.domain.plans import Plan


@dataclass(frozen=True)
class Checkout:
    """A payment page of the provider. The customer enters the card there, so it never reaches Core."""

    id: str
    url: str


@dataclass(frozen=True)
class SeatsChange:
    """``pay_url`` is the page for a payment that waits for the customer, for example because of a declined card."""

    subscription: ProviderSubscription
    pay_url: str | None = None


class IPaymentProvider(ABC):
    """Takes payments. Every method except ``read_event`` can raise PaymentProviderError.

    The pages to return to come from the configuration of the adapter. A change is not final when a method returns:
    the provider reports it with an event.
    """

    @abstractmethod
    async def create_customer(self, workspace_id: UUID) -> str:
        """Return the same customer when it is called again for the workspace soon after."""

    @abstractmethod
    async def open_plan_checkout(self, customer_id: str, workspace_id: UUID, plan: Plan, seats: int) -> Checkout: ...

    @abstractmethod
    async def open_pack_checkout(self, customer_id: str, workspace_id: UUID, pack: PackOffer) -> Checkout: ...

    @abstractmethod
    async def close_checkout(self, checkout_id: str) -> str | None:
        """Stop the payment on this page. If it was already paid there, return the subscription or the payment."""

    @abstractmethod
    async def open_portal(self, customer_id: str, workspace_id: UUID) -> str:
        """Return the address of the page with the cards and the invoices of the customer."""

    @abstractmethod
    async def change_seats(self, subscription_id: str, seats: int, *, charge: bool) -> SeatsChange:
        """With ``charge``, the rest of the month is paid at once and the seats change only after that.

        A change that still waits for its payment is cancelled first. Raises SeatsNotPaidError if the payment was
        refused.
        """

    @abstractmethod
    async def set_renewal(self, subscription_id: str, *, renews: bool) -> None:
        """Without the renewal, the subscription ends together with the paid month."""

    @abstractmethod
    async def end_now(self, subscription_id: str) -> ProviderSubscription: ...

    @abstractmethod
    async def get_subscription(self, subscription_id: str) -> ProviderSubscription | None: ...

    @abstractmethod
    def list_subscriptions(self) -> AsyncIterator[ProviderSubscription]:
        """Return all of them, including the ended ones."""

    @abstractmethod
    async def get_pack_payment(self, payment_id: str) -> PackPayment | None:
        """Return None for a payment that Core did not ask for, or that pays for something else."""

    @abstractmethod
    def list_pack_payments(self, since: datetime) -> AsyncIterator[str]:
        """Return the payments for packs that were made after this moment."""

    @abstractmethod
    async def get_dispute(self, dispute_id: str) -> PaymentDispute | None: ...

    @abstractmethod
    def read_event(self, body: bytes, headers: Mapping[str, str]) -> PaymentEvent:
        """Check the signature and read the message. Raises InvalidWebhookError."""


class IPaymentRepository(ABC):
    """A caller that changes the data of an open workspace holds its lock."""

    @abstractmethod
    async def add_event(self, event: PaymentEvent) -> bool:
        """Return False if the event was processed before. A parallel transaction with the same event is awaited."""

    @abstractmethod
    async def is_processed(self, event_id: str) -> bool: ...

    @abstractmethod
    async def get_customer(self, workspace_id: UUID) -> PaymentCustomer | None: ...

    @abstractmethod
    async def find_workspace(self, customer_id: str) -> UUID | None:
        """Return the workspace of the customer, also when it was deleted after it had paid for a plan."""

    @abstractmethod
    async def save_customer(self, customer: PaymentCustomer) -> None: ...

    @abstractmethod
    async def add_checkout(self, checkout: PaymentCheckout) -> None: ...

    @abstractmethod
    async def find_checkouts(self) -> list[PaymentCheckout]: ...

    @abstractmethod
    async def find_plan_checkouts(self, workspace_id: UUID) -> list[PaymentCheckout]: ...

    @abstractmethod
    async def delete_checkout(self, checkout_id: str) -> None: ...

    @abstractmethod
    async def get(self, subscription_id: str) -> PaidSubscription | None: ...

    @abstractmethod
    async def find_by_workspace(self, workspace_id: UUID) -> list[PaidSubscription]: ...

    @abstractmethod
    async def find_not_ended(self) -> list[PaidSubscription]: ...

    @abstractmethod
    async def find_all(self) -> list[PaidSubscription]: ...

    @abstractmethod
    async def save(self, subscription: PaidSubscription) -> None: ...


class IPaymentIssueRepository(ABC):
    @abstractmethod
    async def report(self, issue: PaymentIssue) -> None:
        """An open issue about the same object gets the new details."""

    @abstractmethod
    async def find(self, *, is_open: bool | None, limit: int, offset: int) -> tuple[list[PaymentIssue], int]:
        """Return one page from the oldest issue, and the number of all matching issues."""

    @abstractmethod
    async def get(self, issue_id: UUID) -> PaymentIssue | None:
        """Lock the issue."""

    @abstractmethod
    async def find_last(self, kind: PaymentIssueKind, external_id: str) -> PaymentIssue | None: ...

    @abstractmethod
    async def resolve(self, issue_id: UUID, user_id: UUID, now: datetime) -> None: ...

    @abstractmethod
    async def find_open_ids(self, kind: PaymentIssueKind) -> set[str]:
        """Return the objects of the provider that have an open issue of this kind."""

    @abstractmethod
    async def resolve_fixed(self, kind: PaymentIssueKind, external_ids: Collection[str], now: datetime) -> None:
        """Close the open issues of this kind about these objects, because the problem has disappeared."""
