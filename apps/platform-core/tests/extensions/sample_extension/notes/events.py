from uuid import UUID

from pydantic import BaseModel
from shared_models.messaging.envelope import EventEnvelope

from platform_core.public import SqlAlchemyUnitOfWork
from sample_extension.notes.models import NoteORM

NOTE_ADDED = "sample.note_added"


class NoteAdded(BaseModel):
    note_id: UUID
    text: str


NoteAddedEvent = EventEnvelope[NoteAdded]


async def save_note(event: EventEnvelope[NoteAdded], uow: SqlAlchemyUnitOfWork) -> None:
    uow.session.add(NoteORM(id=event.payload.note_id, text=event.payload.text))
