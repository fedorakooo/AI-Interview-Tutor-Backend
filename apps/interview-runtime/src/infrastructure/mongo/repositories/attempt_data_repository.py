from uuid import UUID

from motor.motor_asyncio import AsyncIOMotorCollection

from src.domain.interfaces.repositories.attempt_data_repository import IAttemptDataRepository


class AttemptDataRepository(IAttemptDataRepository):
    def __init__(
        self,
        events: AsyncIOMotorCollection,
        assessments: AsyncIOMotorCollection,
        reviews: AsyncIOMotorCollection,
        feedback: AsyncIOMotorCollection,
    ) -> None:
        self._events = events
        self._assessments = assessments
        self._reviews = reviews
        self._feedback = feedback

    async def erase(self, attempt_id: UUID) -> dict[str, int]:
        key = str(attempt_id)
        return {
            "events": (await self._events.delete_many({"session_id": key})).deleted_count,
            "assessments": (await self._assessments.delete_many({"attempt_id": key})).deleted_count,
            "reviews": (await self._reviews.delete_many({"attempt_id": key})).deleted_count,
            "feedback": (await self._feedback.delete_many({"attempt_id": key})).deleted_count,
        }
