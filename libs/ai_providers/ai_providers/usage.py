import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import StrEnum

logger = logging.getLogger(__name__)


class CallOutcome(StrEnum):
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass(frozen=True)
class ModelCall:
    """One call to one model, including the retries made by the provider client.

    The token counts are None when the provider did not report them, which is usual for a failed call.
    """

    operation_id: str
    agent: str
    provider: str
    model: str
    outcome: CallOutcome
    duration_ms: int
    input_tokens: int | None = None
    output_tokens: int | None = None
    error: str | None = None


class IUsageRecorder(ABC):
    """Port that receives every model call as soon as it ends."""

    @abstractmethod
    def record(self, call: ModelCall) -> None:
        """Record one model call."""


class LogUsageRecorder(IUsageRecorder):
    def record(self, call: ModelCall) -> None:
        logger.info(
            "Model call: operation_id=%s agent=%s provider=%s model=%s outcome=%s duration_ms=%s input_tokens=%s "
            "output_tokens=%s error=%s",
            call.operation_id,
            call.agent,
            call.provider,
            call.model,
            call.outcome,
            call.duration_ms,
            call.input_tokens,
            call.output_tokens,
            call.error,
        )
