from abc import ABC, abstractmethod
from uuid import UUID


class ICvAnalysisEraser(ABC):
    """TEMP(step-5.12): the analysis of a candidate CV is in Platform Core while the attempt is here."""

    @abstractmethod
    async def erase(self, cv_correlation_id: UUID) -> None:
        """Delete the extracted CV data. Repeating it, or a CV without a result, is not an error."""
