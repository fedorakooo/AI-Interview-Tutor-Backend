from collections.abc import Sequence
from uuid import UUID

from motor.motor_asyncio import AsyncIOMotorCollection
from pymongo import ASCENDING, ReturnDocument
from pymongo.errors import DuplicateKeyError, PyMongoError

from src.domain.events.outbound_event import OutboundEvent
from src.domain.events.session_event import SessionEvent
from src.domain.exceptions.dependency_errors import DependencyUnavailableError
from src.domain.exceptions.session_errors import EventSeqConflictError, SessionReplacedError
from src.domain.interfaces.repositories.completion_outbox_repository import ICompletionOutboxRepository
from src.domain.interfaces.repositories.interview_event_repository import IInterviewEventRepository
from src.infrastructure.mappers.session_event_mapper import SessionEventMapper


# This database has no transactions here, so its guarantees are weaker until step 4.5 removes it: a crash can leave a
# part of append_many, a takeover can fall between the check of the epoch and the write, and an erased session can start
# again.
class InterviewEventRepository(IInterviewEventRepository):
    def __init__(
        self,
        collection: AsyncIOMotorCollection,
        sessions: AsyncIOMotorCollection,
        outbox: ICompletionOutboxRepository,
    ) -> None:
        self._collection = collection
        self._sessions = sessions
        self._outbox = outbox

    async def ensure_indexes(self) -> None:
        await self._collection.create_index([("session_id", ASCENDING), ("seq", ASCENDING)], unique=True)
        await self._collection.create_index("event_id", unique=True)

    async def claim_epoch(self, session_id: UUID) -> int:
        try:
            session = await self._sessions.find_one_and_update(
                {"_id": str(session_id)},
                {"$inc": {"epoch": 1}},
                upsert=True,
                return_document=ReturnDocument.AFTER,
            )
        except PyMongoError as exc:
            raise DependencyUnavailableError() from exc
        return session["epoch"]

    async def require_epoch(self, session_id: UUID, epoch: int) -> None:
        try:
            session = await self._sessions.find_one({"_id": str(session_id)})
        except PyMongoError as exc:
            raise DependencyUnavailableError() from exc
        if session is None or session["epoch"] != epoch:
            raise SessionReplacedError()

    async def append_many(
        self, session_id: UUID, epoch: int, events: Sequence[SessionEvent], messages: Sequence[OutboundEvent] = ()
    ) -> None:
        await self.require_epoch(session_id, epoch)
        for event in events:
            await self._append(event)
        for message in messages:
            await self._outbox.enqueue(message)

    async def _append(self, event: SessionEvent) -> None:
        document = SessionEventMapper.to_document(event)
        document["created_at"] = event.occurred_at
        try:
            await self._collection.insert_one(document)
        except DuplicateKeyError as exc:
            raise EventSeqConflictError() from exc
        except PyMongoError as exc:
            raise DependencyUnavailableError() from exc

    async def list_events(self, session_id: UUID) -> list[SessionEvent]:
        query = {"session_id": str(session_id)}
        cursor = self._collection.find(query, {"_id": 0, "created_at": 0}).sort("seq", ASCENDING)
        try:
            documents = await cursor.to_list(length=None)
        except PyMongoError as exc:
            raise DependencyUnavailableError() from exc
        return [SessionEventMapper.from_document(document) for document in documents]
