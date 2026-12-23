from datetime import UTC, datetime

from src.app.container import AppContainer, build_container
from src.app.storage import Storage
from src.domain.enums.cv_policy import CvPolicy
from src.domain.interfaces.ai.answer_evaluator import IAnswerEvaluator
from src.domain.interfaces.session.session_lock import ISessionLock
from src.domain.value_objects.interview_context import InterviewContext

from tests.fakes.ai import (
    ScriptedEvaluator,
    ScriptedHintWriter,
    ScriptedInterviewer,
)
from tests.fakes.builders import build_context
from tests.fakes.clients import FakeContextClient
from tests.fakes.messaging import RecordingEventPublisher
from tests.fakes.repositories import (
    InMemoryEventOutboxRepository,
    InMemoryInterviewEventRepository,
    InMemorySessionActivityRepository,
    InMemorySessionDataRepository,
)
from tests.fakes.session import InMemoryLock

FIXED_NOW = datetime(2026, 11, 2, 10, 0, tzinfo=UTC)


class FakeStack:
    def __init__(
        self,
        *,
        context: InterviewContext | None = None,
        context_error: Exception | None = None,
        now: datetime = FIXED_NOW,
        evaluator: IAnswerEvaluator | None = None,
        storage: Storage | None = None,
        lock: ISessionLock | None = None,
    ) -> None:
        self.now = now
        self.context = context or build_context(CvPolicy.REQUIRED)
        self.event_outbox_repository = InMemoryEventOutboxRepository(lambda: self.now)
        self.event_repository = InMemoryInterviewEventRepository(self.event_outbox_repository, lambda: self.now)
        self.session_data_repository = InMemorySessionDataRepository(self.event_repository)
        self.lock = InMemoryLock()
        self.evaluator = evaluator or ScriptedEvaluator()
        self.interviewer = ScriptedInterviewer()
        self.hint_writer = ScriptedHintWriter()
        self.event_publisher = RecordingEventPublisher()
        self.context_client = FakeContextClient(self.context, context_error)
        self.storage = storage or Storage(
            events=self.event_repository,
            activity=InMemorySessionActivityRepository(self.event_repository),
            event_outbox=self.event_outbox_repository,
            session_data=self.session_data_repository,
        )
        self.container: AppContainer = build_container(
            self.storage,
            None,
            None,
            lock=lock or self.lock,
            evaluator=self.evaluator,
            interviewer=self.interviewer,
            hint_writer=self.hint_writer,
            event_publisher=self.event_publisher,
            context_client=self.context_client,
            clock=lambda: self.now,
        )


def completed_stack(
    *,
    context: InterviewContext | None = None,
    complete: bool = True,
    now: datetime = FIXED_NOW,
) -> FakeStack:
    from dataclasses import replace

    from tests.fakes.builders import build_events

    stack = FakeStack(context=context, now=now)
    session_id = stack.context.session_id
    source = build_events(CvPolicy.REQUIRED) if complete else build_events(CvPolicy.REQUIRED)[:-2]
    stack.event_repository.events[session_id] = [replace(event, session_id=session_id) for event in source]
    return stack
