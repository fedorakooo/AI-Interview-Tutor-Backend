"""A small external package. It uses only the public names of Core, as a paid module does."""

from pathlib import Path

from platform_core.public import ErrorResponse, EventHandler, Extension, ExtensionContext, Registration, Subscription
from sample_extension.notes.events import NOTE_ADDED, NoteAddedEvent, save_note
from sample_extension.notes.routes import NoteNotFoundError, create_router


def register(context: ExtensionContext) -> Registration:
    return Registration(
        routers=[create_router(context.unit_of_work)],
        subscriptions=[Subscription("sample_extension.notes", (EventHandler(NOTE_ADDED, NoteAddedEvent, save_note),))],
        errors={NoteNotFoundError: ErrorResponse(404, "NOTE_NOT_FOUND")},
    )


extension = Extension("sample_extension", register, migrations=Path(__file__).with_name("migrations"))
