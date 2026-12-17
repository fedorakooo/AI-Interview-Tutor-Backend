from src.app.storage import Storage

from tests.fakes.repositories import (
    InMemoryAssessmentRepository,
    InMemoryCompletionOutboxRepository,
    InMemoryEventOutboxRepository,
    InMemoryFeedbackRepository,
    InMemoryInterviewEventRepository,
    InMemorySessionActivityRepository,
    InMemorySessionDataRepository,
)


def in_memory_storage(*, unavailable: bool = False) -> Storage:
    completion_outbox = InMemoryCompletionOutboxRepository()
    event_outbox = InMemoryEventOutboxRepository()
    events = InMemoryInterviewEventRepository(completion_outbox, event_outbox)
    assessments = InMemoryAssessmentRepository()
    feedback = InMemoryFeedbackRepository()
    events.unavailable = completion_outbox.unavailable = event_outbox.unavailable = unavailable
    return Storage(
        events=events,
        activity=InMemorySessionActivityRepository(events),
        event_outbox=event_outbox,
        assessments=assessments,
        feedback=feedback,
        completion_outbox=completion_outbox,
        session_data=InMemorySessionDataRepository(events, assessments, feedback),
    )
