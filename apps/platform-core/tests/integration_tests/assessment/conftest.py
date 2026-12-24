from collections import Counter
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from datetime import timedelta
from types import SimpleNamespace
from typing import Any
from uuid import UUID

import httpx
import pytest
import pytest_asyncio
from ai_providers.testing import FakeAiModels
from contracts.assessment import (
    EvidenceLevel,
    ReportTexts,
    ReportTopicText,
    SessionCoverageView,
    SessionEvidenceView,
    SessionMessageView,
    SessionQuoteView,
    SessionResultView,
)
from contracts.interview import InterviewContext, TrainingTemplateSnapshot
from contracts.messaging.envelope import EventEnvelope
from contracts.messaging.interview_events import (
    InterviewAbandoned,
    InterviewAbandonedPayload,
    InterviewCompleted,
    InterviewCompletedPayload,
)
from contracts.messaging.report_events import (
    ReportTextsCompleted,
    ReportTextsCompletedPayload,
    ReportTextsFailed,
    ReportTextsFailedPayload,
)
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from platform_core.assessment.adapters.interview_results import RuntimeInterviewResults
from platform_core.assessment.adapters.unit_of_work import AssessmentUnitOfWork
from platform_core.assessment.application.collection import CollectResults, FinishedInterviews, TextRequests
from platform_core.assessment.application.erasure import EraseExpiredTexts
from platform_core.assessment.application.texts import FinishOverdueTexts, FinishReport, TextResults
from platform_core.assessment.public import InterviewReportReady, InterviewReportReadyPayload
from platform_core.candidate_profile.deletion.steps import DeleteCvsOfAccount, DeleteOldCvs
from platform_core.config import Settings
from platform_core.identity.profile.deletion import FinishAccountDeletions
from platform_core.identity.unit_of_work import IdentityUnitOfWork
from platform_core.knowledge.dictionary import read_skill_dictionary
from platform_core.knowledge.recording import RecordReport
from platform_core.knowledge.unit_of_work import KnowledgeUnitOfWork
from platform_core.notifications.reports import ReportEmails
from platform_core.training.adapters.catalogue_files import read_catalogue
from platform_core.training.adapters.runtime_erasure import RuntimeData
from platform_core.training.adapters.unit_of_work import TrainingUnitOfWork
from platform_core.training.application.catalogue import LoadCatalogue
from platform_core.training.application.erasure import DeleteOldSessions, EraseRuntimeData, EraseSessionsOfAccount
from platform_core.training.domain.session import SessionStatus
from platform_core.workspaces.retention import ApplyRetention
from platform_core.workspaces.unit_of_work import WorkspacesUnitOfWork
from tests.integration_tests.identity.conftest import Session, running_identity
from tests.integration_tests.training.conftest import TOKEN, Interviews
from tests.integration_tests.training.test_sessions import CHOICE

STRONG, ADEQUATE, WEAK = EvidenceLevel.STRONG, EvidenceLevel.ADEQUATE, EvidenceLevel.WEAK
ERASURE = "/api/internal/erasure/"
SKIPPED_TEXT = "Не знаю, дальше"
# The answer of the model to every pasted text. The system template about Python has a topic with the same name.
JOB_DRAFT: dict[str, Any] = {
    "is_technical": True,
    "title": "Python developer",
    "topics": [{"skill": "Data structures and mutability", "required": True, "weight": 1}],
}


class FakeRuntime:
    """The internal API of Interview Runtime. Without a stored result it answers as for an unknown session."""

    def __init__(self) -> None:
        self.results: dict[str, SessionResultView] = {}
        self.requests: list[httpx.Request] = []
        self.status: int | None = None
        self.is_down = False
        self.running: set[str] = set()
        self.erased: list[tuple[str, str]] = []
        self.on_request: Any = None

    async def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.on_request is not None:
            await self.on_request()
        if self.is_down:
            raise httpx.ConnectError("refused", request=request)
        if self.status is not None:
            return httpx.Response(self.status)
        if request.url.path.startswith(ERASURE):
            return self._erase(*request.url.path.removeprefix(ERASURE).split("/"))
        result = self.results.get(request.url.path.rsplit("/", 1)[1])
        if result is None:
            return httpx.Response(404)
        return httpx.Response(200, content=result.model_dump_json())

    def _erase(self, session_id: str, part: str = "all") -> httpx.Response:
        if session_id in self.running:
            return httpx.Response(409)
        self.erased.append((session_id, part))
        if part == "all":
            self.results.pop(session_id, None)
        return httpx.Response(200, json={"deleted": {}})

    def client(self, **options: Any) -> httpx.AsyncClient:
        return httpx.AsyncClient(**options, transport=httpx.MockTransport(self.handle))


@dataclass
class Reports(Interviews):
    """The background steps run only when a test calls them, with the clock of the test."""

    runtime: FakeRuntime = field(default_factory=FakeRuntime)

    def __post_init__(self) -> None:
        super().__post_init__()
        queues = self.settings.rabbitmq
        client = self.runtime.client(base_url="http://runtime")
        interviews = RuntimeInterviewResults(client)
        requests = TextRequests(queues.report_writer_queue_name)
        emails = ReportEmails(queues.send_email_queue_name, self.settings.frontend.interview_report_url)
        finish = FinishReport(emails, self.clock)
        finished = FinishedInterviews(AssessmentUnitOfWork.sharing, self.clock)
        self.record_report = RecordReport(KnowledgeUnitOfWork.sharing, read_skill_dictionary(), self.clock)
        self.subscriptions = (
            finished.subscription(queues.finished_interviews_queue_name),
            TextResults(AssessmentUnitOfWork.sharing, finish).subscription(queues.report_results_queue_name),
        )
        self.collect = CollectResults(self.reports_unit_of_work, interviews, requests, self.clock)
        self.erase_runtime = EraseRuntimeData(self.unit_of_work, RuntimeData(client), self.clock)
        steps = [DeleteCvsOfAccount(), EraseSessionsOfAccount(TrainingUnitOfWork.sharing, self.clock)]
        self.finish_deletions = FinishAccountDeletions(
            lambda: IdentityUnitOfWork(self.session_factory), steps, self.clock
        )
        self.erase_expired_texts = EraseExpiredTexts(self.reports_unit_of_work, self.clock)
        self.apply_retention = ApplyRetention(
            lambda: WorkspacesUnitOfWork(self.session_factory),
            [DeleteOldCvs(), DeleteOldSessions(TrainingUnitOfWork.sharing, self.clock)],
            self.clock,
        )
        self.finish_overdue = FinishOverdueTexts(self.reports_unit_of_work, requests, finish, self.clock)

    def reports_unit_of_work(self) -> AssessmentUnitOfWork:
        return AssessmentUnitOfWork(self.session_factory)

    async def deliver(self, *events: EventEnvelope[Any]) -> None:
        """Handle the messages one after another. Without the inbox a repeat reaches the handler too."""
        handlers = {
            item.event_type: item.handle for subscription in self.subscriptions for item in subscription.handlers
        }
        for event in events:
            async with self.reports_unit_of_work() as uow:
                await handlers[event.event_type](event, uow)

    async def interview(self, person: Session, workspace_id: str | None = None) -> str:
        """Start an interview with the system template about Python and return its id."""
        workspace_id = workspace_id or await self.personal(person)
        return await self.started(workspace_id, person, await self.system_version(workspace_id, person), **CHOICE)

    async def get_context(self, session_id: str) -> InterviewContext:
        response = await self.context(session_id)
        assert response.status_code == 200, response.text
        return InterviewContext.model_validate_json(response.content)

    async def conduct(
        self,
        session_id: str,
        levels: dict[str, EvidenceLevel] | EvidenceLevel = STRONG,
        *,
        assisted: bool = False,
        skipped: bool = False,
        answers: int | None = None,
    ) -> None:
        """Give Runtime a result with enough answers for a verdict about every topic in ``levels``, or ``answers``."""
        context = await self.get_context(session_id)
        assert isinstance(context.template, TrainingTemplateSnapshot)
        messages: list[SessionMessageView] = []
        evidence: list[SessionEvidenceView] = []
        for topic in context.template.topics:
            level = levels if isinstance(levels, EvidenceLevel) else levels.get(topic.id)
            if level is None:
                continue
            for number in range(answers or topic.min_evidence):
                seq = len(messages) + 1
                text = SKIPPED_TEXT if skipped else f"Private answer {number} about {topic.id}, said in full"
                quote = text if skipped else text.split(",")[0]
                messages.append(SessionMessageView(seq=seq, role="interviewer", text=f"Question about {topic.id}?"))
                messages.append(SessionMessageView(seq=seq + 1, role="candidate", text=text, is_skipped=skipped))
                evidence.append(
                    SessionEvidenceView(
                        focus_id=topic.id,
                        question_seq=seq,
                        answer_seq=seq + 1,
                        level=level,
                        matched_signals=[],
                        quotes=[SessionQuoteView(event_seq=seq + 1, start=0, end=len(quote), text=quote)],
                        reasoning="A fair answer.",
                        is_assisted=assisted,
                    )
                )
        self.runtime.results[session_id] = SessionResultView(
            session_id=UUID(session_id),
            template_version=context.template_version,
            messages=messages,
            evidence=evidence,
            coverage=[
                SessionCoverageView(focus_id=item.id, covered_must_cover=item.must_cover[:1])
                for item in context.template.topics
            ],
        )

    async def report(self, person: Session, workspace_id: str | None = None, **result: Any) -> str:
        """End an interview, store its scores and return the id of the session."""
        session_id = await self.interview(person, workspace_id)
        await self.score(session_id, **result)
        return session_id

    async def score(self, session_id: str, **result: Any) -> None:
        await self.conduct(session_id, **result)
        await self.deliver(completed(session_id))
        assert await self.collect()

    async def erase_in_runtime(self) -> list[tuple[str, str]]:
        """Run the task until nothing is due and return what Runtime has erased since the last call."""
        while await self.erase_runtime():
            pass
        erased, self.runtime.erased = self.runtime.erased, []
        return erased

    async def delete_account(self, person: Session) -> None:
        """The application has the real clock, which is a little ahead of the clock of the test."""
        response = await person.request("DELETE", "/user/me/")
        assert response.status_code == 204, response.text
        self.wait(minutes=1)

    async def deletion_status(self, person: Session) -> str:
        """Run the task that finishes the deletions of accounts first."""
        await self.finish_deletions()
        [row] = await self.query("SELECT status FROM account_deletions WHERE user_id = :id", id=person.user_id)
        return str(row.status)

    async def deliver_end(self, session_id: str) -> None:
        """Let Training know too, so the person can start another interview."""
        await self.report_finish(session_id, SessionStatus.COMPLETED)

    async def assessment(self, session_id: str) -> Any:
        [row] = await self.query("SELECT * FROM assessments WHERE session_id = :id", id=UUID(session_id))
        return row

    async def verdicts(self, session_id: str) -> Counter[str]:
        rows = await self.query(
            "SELECT verdict FROM assessment_topics JOIN assessments ON id = assessment_id WHERE session_id = :id",
            id=UUID(session_id),
        )
        return Counter(row.verdict for row in rows)

    async def details(self, session_id: str) -> Any:
        [row] = await self.query(
            "SELECT assessment_details.* FROM assessment_details JOIN assessments ON id = assessment_id"
            " WHERE session_id = :id",
            id=UUID(session_id),
        )
        return row

    async def tasks(self) -> list[Any]:
        return await self.query(
            "SELECT message_id, body FROM outbox_messages WHERE routing_key = :queue ORDER BY id",
            queue=self.settings.rabbitmq.report_writer_queue_name,
        )

    async def report_emails(self) -> list[dict[str, Any]]:
        return [item for item in await self.identity.emails() if item["template"] == "report_ready"]

    async def texts_input(self, assessment_id: UUID, token: str | None = TOKEN) -> httpx.Response:
        """Ask as the worker does."""
        headers = {"X-Internal-Service-Token": token} if token is not None else {}
        path = f"/api/internal/assessments/{assessment_id}/report-texts-input"
        return await self.identity.client.get(path, headers=headers)

    async def texts(self, session_id: str, summary: str = "A clear summary.", **changes: Any) -> ReportTextsCompleted:
        """The answer of the worker with a text for every topic that it was asked about."""
        assessment, details = await self.assessment(session_id), await self.details(session_id)
        topics = [
            ReportTopicText(topic_id=item["topic_id"], explanation="A clear explanation.", improvement="Read more.")
            for item in details.topics
            if item["evidence"]
        ]
        payload = ReportTextsCompletedPayload(
            assessment_id=assessment.id,
            texts=ReportTexts(summary=summary, topics=topics),
            prompt_version="report-texts-1",
            model="openai:test",
        )
        return ReportTextsCompleted(payload=payload.model_copy(update=changes))

    async def order_quiz(self, person: Session, workspace_id: str, title: str) -> None:
        response = await person.request(
            "POST",
            f"/workspaces/{workspace_id}/quizzes",
            json={"topic": {"title": title}, "level": "junior", "language": "en"},
            headers={"Idempotency-Key": "quiz"},
        )
        assert response.status_code == 201, response.text

    async def finished_report(self, person: Session, workspace_id: str | None = None, **result: Any) -> str:
        session_id = await self.report(person, workspace_id, **result)
        await self.deliver(await self.texts(session_id))
        await self.record_profile(session_id)
        return session_id

    async def record_profile(self, session_id: str) -> None:
        """Deliver the event of the finished report to the knowledge profile."""
        payload = InterviewReportReadyPayload(
            assessment_id=(await self.assessment(session_id)).id, session_id=UUID(session_id)
        )
        await self.deliver_report(InterviewReportReady(payload=payload))

    async def deliver_report(self, event: InterviewReportReady) -> None:
        async with self.reports_unit_of_work() as uow:
            await self.record_report.record(event, uow)

    async def complain(
        self, workspace_id: str, by: Session, session_id: str, comment: str = "The score is too low", **body: Any
    ) -> httpx.Response:
        path = f"/workspaces/{workspace_id}/interview-sessions/{session_id}/report-feedback"
        return await by.request("PUT", path, json={"comment": comment, **body})

    def wait(self, **time: float) -> None:
        self.now += timedelta(**time)


def completed(session_id: str) -> InterviewCompleted:
    return InterviewCompleted(payload=InterviewCompletedPayload(session_id=UUID(session_id)))


def abandoned(session_id: str) -> InterviewAbandoned:
    return InterviewAbandoned(payload=InterviewAbandonedPayload(session_id=UUID(session_id)))


def failed_texts(assessment_id: UUID) -> ReportTextsFailed:
    return ReportTextsFailed(payload=ReportTextsFailedPayload(assessment_id=assessment_id, error_code="MODEL_FAILED"))


def ids(rows: Sequence[Any]) -> list[UUID]:
    return [row.message_id for row in rows]


@pytest.fixture
def draft_models() -> FakeAiModels:
    return FakeAiModels([JOB_DRAFT] * 2)


@pytest_asyncio.fixture
async def reports(
    settings: Settings,
    engine: AsyncEngine,
    session_factory: async_sessionmaker[AsyncSession],
    draft_models: FakeAiModels,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[Reports]:
    """The routes of the application ask the same fake Runtime as the steps of the test."""
    settings.internal_service_token = SecretStr(TOKEN)
    runtime = FakeRuntime()
    monkeypatch.setattr("platform_core.training.module.AiModels", lambda *_: draft_models)
    monkeypatch.setattr("platform_core.container.httpx", SimpleNamespace(AsyncClient=runtime.client))
    async with running_identity(settings, engine) as identity:
        reports = Reports(identity, settings, session_factory, runtime=runtime)
        await LoadCatalogue(reports.unit_of_work, read_catalogue)()
        yield reports
        await identity.query("TRUNCATE cv_file_deletions")
