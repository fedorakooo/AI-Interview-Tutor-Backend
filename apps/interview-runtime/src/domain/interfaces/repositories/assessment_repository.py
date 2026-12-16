from abc import ABC, abstractmethod
from uuid import UUID

from src.domain.entities.assessment import Assessment
from src.domain.entities.review_entry import ReviewEntry


class IAssessmentRepository(ABC):
    """Persistence port for assessment reports and reviewer entries."""

    @abstractmethod
    async def get(self, session_id: UUID) -> Assessment | None:
        """Return the stored report of a session without reviews."""

    @abstractmethod
    async def save(self, assessment: Assessment) -> None:
        """Store the generated report of a session, keeping the first one on a race."""

    @abstractmethod
    async def add_review(self, session_id: UUID, focus_id: str, entry: ReviewEntry) -> None:
        """Append a review entry to a focus area without changing earlier entries."""

    @abstractmethod
    async def list_reviews(self, session_id: UUID) -> dict[str, list[ReviewEntry]]:
        """Return the review entries of a session by focus area in creation order."""
