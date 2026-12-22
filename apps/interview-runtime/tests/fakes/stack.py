from datetime import UTC, datetime

from src.app.container import AppContainer, build_container
from src.app.storage import Storage
from src.domain.enums.cv_policy import CvPolicy
from src.domain.exceptions.interview_context_errors import InterviewContextNotFoundError
from src.domain.interfaces.ai.answer_evaluator import IAnswerEvaluator
from src.domain.interfaces.ai.assessment_text_writer import IAssessmentTextWriter
from src.domain.interfaces.ai.feedback_writer import IFeedbackWriter
from src.domain.interfaces.ai.spec_drafter import ISpecDrafter
from src.domain.interfaces.session.session_lock import ISessionLock
from src.domain.value_objects.candidate_cv import CandidateCv
from src.domain.value_objects.interview_context import InterviewContext

from tests.fakes.ai import (
    FakeSpecDrafter,
    ScriptedEvaluator,
    ScriptedFeedbackWriter,
    ScriptedHintWriter,
    ScriptedInterviewer,
    ScriptedTextWriter,
)
from tests.fakes.builders import build_context
from tests.fakes.clients import FakeContextClient
from tests.fakes.messaging import RecordingEventPublisher, RecordingPublisher
from tests.fakes.repositories import (
    FakeCvRepository,
    InMemoryAssessmentRepository,
    InMemoryCompletionOutboxRepository,
    InMemoryEventOutboxRepository,
    InMemoryFeedbackRepository,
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
        cv: CandidateCv | None = CandidateCv(),
        now: datetime = FIXED_NOW,
        evaluator: IAnswerEvaluator | None = None,
        text_writer: IAssessmentTextWriter | None = None,
        feedback_writer: IFeedbackWriter | None = None,
        spec_drafter: ISpecDrafter | None = None,
        storage: Storage | None = None,
        lock: ISessionLock | None = None,
    ) -> None:
        self.now = now
        self.context = context or build_context(CvPolicy.REQUIRED)
        self.assessment_repository = InMemoryAssessmentRepository()
        self.feedback_repository = InMemoryFeedbackRepository()
        self.completion_outbox_repository = InMemoryCompletionOutboxRepository()
        self.event_outbox_repository = InMemoryEventOutboxRepository(lambda: self.now)
        self.event_repository = InMemoryInterviewEventRepository(
            self.completion_outbox_repository, self.event_outbox_repository, lambda: self.now
        )
        self.session_data_repository = InMemorySessionDataRepository(
            self.event_repository, self.assessment_repository, self.feedback_repository
        )
        self.cv_repository = FakeCvRepository(cv)
        self.lock = InMemoryLock()
        self.evaluator = evaluator or ScriptedEvaluator()
        self.interviewer = ScriptedInterviewer()
        self.hint_writer = ScriptedHintWriter()
        self.text_writer = text_writer or ScriptedTextWriter()
        self.feedback_writer = feedback_writer or ScriptedFeedbackWriter()
        self.spec_drafter = spec_drafter or FakeSpecDrafter()
        self.publisher = RecordingPublisher()
        self.event_publisher = RecordingEventPublisher()
        served = FakeContextClient(self.context, context_error)
        other = FakeContextClient(self.context, InterviewContextNotFoundError())
        is_legacy = self.context.source_reference is not None
        self.context_client, self.other_context_client = served, other
        self.core_context_client = other if is_legacy else served
        self.legacy_context_client = served if is_legacy else other
        self.storage = storage or Storage(
            events=self.event_repository,
            activity=InMemorySessionActivityRepository(self.event_repository),
            event_outbox=self.event_outbox_repository,
            assessments=self.assessment_repository,
            feedback=self.feedback_repository,
            completion_outbox=self.completion_outbox_repository,
            session_data=self.session_data_repository,
        )
        self.container: AppContainer = build_container(
            self.storage,
            None,
            None,
            cv_repository=self.cv_repository,
            lock=lock or self.lock,
            evaluator=self.evaluator,
            interviewer=self.interviewer,
            hint_writer=self.hint_writer,
            assessment_text_writer=self.text_writer,
            feedback_writer=self.feedback_writer,
            spec_drafter=self.spec_drafter,
            completed_publisher=self.publisher,
            event_publisher=self.event_publisher,
            core_context_client=self.core_context_client,
            legacy_context_client=self.legacy_context_client,
            clock=lambda: self.now,
        )


def completed_stack(
    *,
    context: InterviewContext | None = None,
    complete: bool = True,
    text_writer: IAssessmentTextWriter | None = None,
    feedback_writer: IFeedbackWriter | None = None,
    now: datetime = FIXED_NOW,
) -> FakeStack:
    from dataclasses import replace

    from tests.fakes.builders import build_events

    stack = FakeStack(context=context, now=now, text_writer=text_writer, feedback_writer=feedback_writer)
    session_id = stack.context.session_id
    source = build_events(CvPolicy.REQUIRED) if complete else build_events(CvPolicy.REQUIRED)[:-2]
    stack.event_repository.events[session_id] = [replace(event, session_id=session_id) for event in source]
    return stack
