from src.app.storage import Storage

from tests.fakes.repositories import (
    InMemoryAssessmentRepository,
    InMemoryCompletionOutboxRepository,
    InMemoryFeedbackRepository,
    InMemoryInterviewEventRepository,
    InMemorySessionDataRepository,
)


def in_memory_storage(*, unavailable: bool = False) -> Storage:
    events = InMemoryInterviewEventRepository()
    assessments = InMemoryAssessmentRepository()
    feedback = InMemoryFeedbackRepository()
    completion_outbox = InMemoryCompletionOutboxRepository()
    events.unavailable = completion_outbox.unavailable = unavailable
    return Storage(
        name="fake",
        events=events,
        assessments=assessments,
        feedback=feedback,
        completion_outbox=completion_outbox,
        session_data=InMemorySessionDataRepository(events, assessments, feedback),
    )
