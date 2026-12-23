"""The internal cost of the service in microdollars. One credit is 1000 microdollars. Users never see it."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from uuid import UUID

TOKENS_PER_PRICE = 1_000_000


@dataclass(frozen=True)
class ModelPrice:
    """Microdollars for a million tokens."""

    input_price: int
    output_price: int


@dataclass(frozen=True)
class ModelUsage:
    """One call to a model. ``usage_id`` comes from its message, so a repeated message is stored once.

    The numbers of tokens are empty when the provider did not report them. ``operation_id`` is the operation of the
    reservation, and it is empty for a call outside an interview.
    """

    usage_id: UUID
    workspace_id: UUID
    provider: str
    model: str
    input_tokens: int | None
    output_tokens: int | None
    occurred_at: datetime
    operation_id: UUID | None = None

    def cost(self, price: ModelPrice | None) -> int | None:
        """Return the cost rounded to a microdollar, or None when the price or the number of tokens is unknown."""
        if price is None or self.input_tokens is None or self.output_tokens is None:
            return None
        total = self.input_tokens * price.input_price + self.output_tokens * price.output_price
        return (total + TOKENS_PER_PRICE // 2) // TOKENS_PER_PRICE


class LedgerEntryKind(StrEnum):
    INTERVIEW_SETTLED = "interview_settled"
    INTERVIEW_REFUNDED = "interview_refunded"
    MODEL_USAGE = "model_usage"


@dataclass(frozen=True)
class LedgerEntry:
    """``amount`` is in microdollars, and it is empty for usage without a known price.

    With ``pack_id``, the interviews were taken from the pack and not from the period.
    """

    entry_id: UUID
    kind: LedgerEntryKind
    workspace_id: UUID
    occurred_at: datetime
    period_id: UUID | None = None
    pack_id: UUID | None = None
    operation_id: UUID | None = None
    interviews: int = 0
    amount: int | None = 0
    provider: str | None = None
    model: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
