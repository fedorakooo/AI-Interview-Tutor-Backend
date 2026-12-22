from abc import ABC, abstractmethod

from src.domain.events.model_usage_recorded import ModelUsageRecorded


class IModelUsageSink(ABC):
    """Outbound port for the cost of model calls. It keeps the cost also when the result of the call is discarded."""

    @abstractmethod
    def add(self, event: ModelUsageRecorded) -> None:
        """Take the usage of one call without waiting, so that a cancelled turn can report it too."""
