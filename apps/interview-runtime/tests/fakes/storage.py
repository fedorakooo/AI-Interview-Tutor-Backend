from src.app.storage import Storage

from tests.fakes.repositories import (
    InMemoryEventOutboxRepository,
    InMemoryInterviewEventRepository,
    InMemorySessionActivityRepository,
    InMemorySessionDataRepository,
)


def in_memory_storage(*, unavailable: bool = False) -> Storage:
    event_outbox = InMemoryEventOutboxRepository()
    events = InMemoryInterviewEventRepository(event_outbox)
    events.unavailable = event_outbox.unavailable = unavailable
    return Storage(
        events=events,
        activity=InMemorySessionActivityRepository(events),
        event_outbox=event_outbox,
        session_data=InMemorySessionDataRepository(events),
    )
