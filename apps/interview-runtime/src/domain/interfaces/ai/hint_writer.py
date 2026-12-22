from abc import ABC, abstractmethod

from src.domain.value_objects.hint_request import HintRequest


class IHintWriter(ABC):
    """Port of the model that helps a candidate with a question without answering it."""

    @abstractmethod
    async def write(self, request: HintRequest) -> str:
        """Write a short hint for the open question."""
