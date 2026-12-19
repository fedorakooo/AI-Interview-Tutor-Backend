from uuid import UUID, uuid4

from src.application.dtos.message_completed import MessageCompleted
from src.application.dtos.session_finished import SessionFinished
from src.domain.entities.interview_connection import InterviewConnection
from src.domain.enums.cv_policy import CvPolicy
from src.domain.events.interviewer_message import InterviewerMessage
from src.domain.events.session_event import SessionEvent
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
        self.connection = InterviewConnection(session_id=self.context.session_id, context=self.context, epoch=1)
        self.evaluator = evaluator or ScriptedEvaluator()
        self.stack = FakeStack(context=self.context, cv=cv, evaluator=self.evaluator)
        self.container = self.stack.container
        self.journal = self.stack.event_repository
        self.lock = self.stack.lock
        self.interviewer = self.stack.interviewer
        self.cv_provider = self.stack.cv_repository
        self.publisher = self.stack.publisher
        self.outbox = self.stack.completion_outbox_repository
        self.event_outbox = self.stack.event_outbox_repository
        self.hint_writer = self.stack.hint_writer
        self.journal.epochs[self.session_id] = self.connection.epoch

    @property
    def now(self):
        return self.stack.now

    @now.setter
    def now(self, value) -> None:
        self.stack.now = value

    @property
    def session_id(self) -> UUID:
        return self.connection.session_id

    async def reconnect(self) -> None:
        """Take over the session with a new connection, as a client does after it has lost the old one."""
        self.connection = await self.container.interview_session_service.register_connection(self.connection)

    async def pause(self) -> None:
        await self.container.interview_session_service.pause(self.connection)

    async def store(self, *events: SessionEvent) -> None:
        """Write events as the current connection."""
        await self.journal.append_many(self.session_id, self.connection.epoch, events)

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

    async def hint(self, turn_id: UUID | None = None) -> list:
        commands = self.container.interview_command_service
        return [output async for output in commands.request_hint(self.connection, turn_id or uuid4())]

    async def skip(self, turn_id: UUID | None = None) -> list:
        commands = self.container.interview_command_service
        return [output async for output in commands.skip_question(self.connection, turn_id or uuid4())]

    async def end(self) -> list:
        return [output async for output in self.container.interview_command_service.end_session(self.connection)]

    @property
    def core_events(self) -> list[str]:
        """The names of the events for Core in the order of their writing."""
        return [type(event).__name__ for event in self.event_outbox.events]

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
