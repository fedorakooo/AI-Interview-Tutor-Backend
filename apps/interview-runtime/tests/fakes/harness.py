from uuid import UUID, uuid4

from src.application.dtos.message_completed import MessageCompleted
from src.application.dtos.session_finished import SessionFinished
from src.domain.entities.interview_connection import InterviewConnection
from src.domain.enums.cv_policy import CvPolicy
from src.domain.events.interviewer_message import InterviewerMessage
from src.domain.services.journal_folder import JournalFolder
from src.domain.value_objects.candidate_cv import CandidateCv
from src.domain.value_objects.cv_experience import CvExperience
from src.domain.value_objects.interview_context import InterviewContext

from tests.fakes.ai import ScriptedEvaluator
from tests.fakes.builders import build_context
from tests.fakes.stack import FakeStack

TEST_CV = CandidateCv(
    specialization="Backend developer",
    skills=("Python", "PostgreSQL"),
    experience=(CvExperience(role="Engineer", company="Acme", technologies=("FastAPI",)),),
)


class Harness:
    def __init__(
        self,
        policy: CvPolicy = CvPolicy.REQUIRED,
        cv: CandidateCv | None = TEST_CV,
        evaluator: ScriptedEvaluator | None = None,
        kind: str = "legacy",
        context: InterviewContext | None = None,
    ) -> None:
        self.context = context or build_context(policy, kind, cv)
        self.connection = InterviewConnection(session_id=self.context.session_id, context=self.context)
        self.evaluator = evaluator or ScriptedEvaluator()
        self.stack = FakeStack(context=self.context, cv=cv, evaluator=self.evaluator)
        self.container = self.stack.container
        self.journal = self.stack.event_repository
        self.lock = self.stack.lock
        self.interviewer = self.stack.interviewer
        self.cv_provider = self.stack.cv_repository
        self.publisher = self.stack.publisher
        self.outbox = self.stack.completion_outbox_repository
        self.presence = self.stack.presence

    @property
    def now(self):
        return self.stack.now

    @now.setter
    def now(self, value) -> None:
        self.stack.now = value

    @property
    def session_id(self) -> UUID:
        return self.connection.session_id

    async def open(self, last_event_id: UUID | None = None) -> list:
        """Open the session as a client that has the whole transcript, unless its last event is given."""
        events = self.journal.events.get(self.session_id)
        last_event_id = last_event_id or (events[-1].event_id if events else None)
        return [
            output
            async for output in self.container.interview_session_service.open_session(self.connection, last_event_id)
        ]

    async def answer(self, text: str = "I would profile the query first", turn_id=None) -> list:
        turn_id = turn_id or uuid4()
        return [
            output async for output in self.container.interview_session_service.answer(self.connection, turn_id, text)
        ]

    def message_event(self, output: MessageCompleted) -> InterviewerMessage:
        return next(
            e
            for e in self.journal.events[self.session_id]
            if isinstance(e, InterviewerMessage) and e.event_id == output.event_id
        )

    async def state(self):
        return JournalFolder.fold(self.journal.events[self.session_id])

    async def run_to_completion(self) -> list:
        outputs = await self.open()
        for _ in range(40):
            if isinstance(outputs[-1], SessionFinished):
                return outputs
            outputs = await self.answer("a considered answer about the topic")
        raise AssertionError("interview did not complete")
