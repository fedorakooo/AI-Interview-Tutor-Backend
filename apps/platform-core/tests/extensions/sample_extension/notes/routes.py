from collections.abc import Callable
from uuid import UUID, uuid4

from fastapi import APIRouter

from platform_core.public import SqlAlchemyOutbox, SqlAlchemyUnitOfWork
from sample_extension.notes.events import NOTE_ADDED, NoteAdded, NoteAddedEvent
from sample_extension.notes.models import NoteORM


class NoteNotFoundError(Exception): ...


def create_router(unit_of_work: Callable[[], SqlAlchemyUnitOfWork]) -> APIRouter:
    router = APIRouter(prefix="/sample/notes")

    @router.post("", status_code=202)
    async def add(text: str) -> UUID:
        note_id = uuid4()
        async with unit_of_work() as uow:
            event = NoteAddedEvent(event_type=NOTE_ADDED, payload=NoteAdded(note_id=note_id, text=text))
            await SqlAlchemyOutbox(uow.session).add_event(event)
        return note_id

    @router.get("/{note_id}")
    async def get(note_id: UUID) -> str:
        async with unit_of_work() as uow:
            note = await uow.session.get(NoteORM, note_id)
            if note is None:
                raise NoteNotFoundError("The note does not exist")
            return note.text

    return router
