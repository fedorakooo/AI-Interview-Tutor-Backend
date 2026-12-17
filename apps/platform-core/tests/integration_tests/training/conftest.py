import json
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
import pytest_asyncio
from ai_providers.testing import FakeAiModels
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from platform_core.billing.module import build_billing
from platform_core.config import Settings
from platform_core.identity.public import get_account
from platform_core.notifications.plans import PlanEmails
from platform_core.training.adapters.catalogue_files import read_catalogue
from platform_core.training.adapters.unit_of_work import TrainingUnitOfWork
from platform_core.training.application.catalogue import LoadCatalogue
from platform_core.training.application.sessions import ExpireSessions, InterviewSessions
from platform_core.training.domain.session import SessionOutcome
from platform_core.training.public import IInterviewSessions
from tests.integration_tests.identity.conftest import Session, running_identity
from tests.integration_tests.workspaces.conftest import Workspaces

GENERATED = {
    "title": "Databases",
    "duration_minutes": 20,
    "topics": [{"skill": "SQL", "weight": 2, "must_cover": ["joins"]}, {"skill": "Indexes", "weight": 1}],
}


def content(title: str = "Backend basics", **template: Any) -> dict[str, Any]:
    topic = {
        "id": "sql",
        "skill": "SQL",
        "required": True,
        "weight": 100,
        "guidance": "Secret guidance",
        "must_cover": ["Secret point"],
        "strong_signals": ["Secret strong signal"],
        "weak_signals": ["Secret weak signal"],
    }
    question = {"focus_id": "sql", "text": "Secret question", "reference_answer": "Secret answer"}
    snapshot = {
        "level": "middle",
        "language": "en",
        "duration_minutes": 45,
        "mode": "technical",
        "question_count": 5,
        "topics": [topic],
        "custom_questions": [question],
    }
    return {"title": title, "template": {**snapshot, **template}}


class Training(Workspaces):
    async def create(self, workspace_id: str, by: Session, **changes: Any) -> str:
        response = await by.request("POST", f"/workspaces/{workspace_id}/training-templates", json=content(**changes))
        assert response.status_code == 201, response.text
        return str(response.json()["id"])

    async def publish(self, workspace_id: str, by: Session, template_id: str) -> dict[str, Any]:
        path = f"/workspaces/{workspace_id}/training-templates/{template_id}/versions"
        response = await by.request("POST", path)
        assert response.status_code == 201, response.text
        version: dict[str, Any] = response.json()
        return version


@pytest.fixture
def models(monkeypatch: pytest.MonkeyPatch) -> FakeAiModels:
    """The application gets this fake instead of the configured models."""
    models = FakeAiModels([GENERATED])
    monkeypatch.setattr("platform_core.training.module.AiModels", lambda *_: models)
    return models


@pytest_asyncio.fixture
async def training(settings: Settings, engine: AsyncEngine, models: FakeAiModels) -> AsyncIterator[Training]:
    async with running_identity(settings, engine) as identity:
        yield Training(identity)


@pytest.fixture
def unit_of_work(session_factory: async_sessionmaker[AsyncSession]) -> Callable[[], TrainingUnitOfWork]:
    return lambda: TrainingUnitOfWork(session_factory)


@pytest_asyncio.fixture
async def catalogue(training: Training, unit_of_work: Callable[[], TrainingUnitOfWork]) -> None:
    """The tests run without the background tasks, and the clean-up of the users empties the templates too."""
    await LoadCatalogue(unit_of_work, read_catalogue)()


TOKEN = "internal-test-token"
CONSENT = {"kind": "cv_ai_provider", "document_version": "2026-12-16"}
CV = {
    "user_name": "Robin Vale",
    "specialization": "Backend developer",
    "skills": [{"name": "Python"}],
    "experience": [{"company": "Northwind", "role": "Developer", "technologies": ["PostgreSQL"]}],
}
# The window for the start, the time for the message about it and a little more.
LATE = timedelta(minutes=35, seconds=5)


@dataclass
class Interviews(Training):
    """The application runs without background tasks, so a test calls ``expire`` at the moment that it needs."""

    settings: Settings
    session_factory: async_sessionmaker[AsyncSession]
    now: datetime = field(default_factory=lambda: datetime.now(UTC))

    def __post_init__(self) -> None:
        notifier = PlanEmails("test.send-email", "http://localhost:3000/workspace-plan")
        self.usage = build_billing(self.settings.billing, self.session_factory, notifier, self.clock).interview_usage
        self.sessions: IInterviewSessions = InterviewSessions(TrainingUnitOfWork.sharing, self.usage, self.clock)
        self.expire_one = ExpireSessions(self.unit_of_work, self.usage, self.clock)

    def clock(self) -> datetime:
        return self.now

    def unit_of_work(self) -> TrainingUnitOfWork:
        return TrainingUnitOfWork(self.session_factory)

    async def query(self, statement: str, **parameters: Any) -> list[Any]:
        return await self.identity.query(statement, **parameters)

    async def personal(self, session: Session) -> str:
        [row] = await self.query(
            "SELECT id FROM workspaces WHERE owner_user_id = :id AND kind = 'personal'", id=session.user_id
        )
        return str(row.id)

    async def system_version(self, workspace_id: str, by: Session, key: str = "python") -> str:
        response = await by.request("GET", f"/workspaces/{workspace_id}/training-catalogue")
        assert response.status_code == 200, response.text
        return str(next(item["version_id"] for item in response.json() if item["key"] == key))

    async def own_version(self, workspace_id: str, by: Session, **changes: Any) -> str:
        """Publish a template of the organization and return the id of its version."""
        template_id = await self.create(workspace_id, by, **changes)
        return str((await self.publish(workspace_id, by, template_id))["id"])

    async def allow_self_training(self, workspace_id: str, by: Session) -> None:
        changes = {"personal_features_enabled": True}
        response = await by.request("PATCH", f"/workspaces/{workspace_id}", json=changes)
        assert response.status_code == 200, response.text

    async def accept(self, session: Session) -> None:
        response = await session.request("POST", "/user/me/consents", json=CONSENT)
        assert response.status_code == 201, response.text

    async def add_cv(self, workspace_id: str, owner: Session, status: str = "completed") -> str:
        """Store a CV as the analysis leaves it. These tests need no file and no worker."""
        cv_id, is_completed = uuid4(), status == "completed"
        await self.query(
            "INSERT INTO cv_documents"
            " (id, workspace_id, user_id, correlation_id, object_key, status, error_code, data, schema_version)"
            " VALUES (:id, :workspace_id, :user_id, :correlation_id, :object_key, :status, :error_code,"
            " CAST(:data AS jsonb), :schema_version)",
            id=cv_id,
            workspace_id=UUID(workspace_id),
            user_id=owner.user_id,
            correlation_id=uuid4(),
            object_key=f"cvs/{cv_id}.pdf",
            status=status,
            error_code="INVALID_PDF" if status == "failed" else None,
            data=json.dumps(CV) if is_completed else None,
            schema_version=1 if is_completed else None,
        )
        return str(cv_id)

    async def start(
        self, workspace_id: str, by: Session, version_id: str, key: str | None = None, **body: Any
    ) -> httpx.Response:
        """Send the request. A system template also needs ``level`` and ``language``."""
        return await by.request(
            "POST",
            f"/workspaces/{workspace_id}/interview-sessions",
            json={"template_version_id": version_id, **body},
            headers={"Idempotency-Key": key or uuid4().hex},
        )

    async def started(self, workspace_id: str, by: Session, version_id: str, **body: Any) -> str:
        response = await self.start(workspace_id, by, version_id, **body)
        assert response.status_code == 201, response.text
        return str(response.json()["id"])

    async def token(self, workspace_id: str, by: Session, session_id: str) -> httpx.Response:
        return await by.request("POST", f"/workspaces/{workspace_id}/interview-sessions/{session_id}/connection-token")

    async def context(self, session_id: str, token: str | None = TOKEN) -> httpx.Response:
        """Ask as Interview Runtime does."""
        headers = {"X-Internal-Service-Token": token} if token is not None else {}
        path = f"/api/internal/interview-sessions/{session_id}/context"
        return await self.identity.client.get(path, headers=headers)

    async def status(self, session_id: str) -> str:
        [row] = await self.query("SELECT status FROM interview_sessions WHERE id = :id", id=UUID(session_id))
        return str(row.status)

    async def counters(self, workspace_id: str) -> tuple[int, int]:
        """Return the used and the reserved interviews of the only period."""
        rows = await self.query(
            "SELECT used, reserved FROM usage_periods WHERE workspace_id = :id", id=UUID(workspace_id)
        )
        assert len(rows) <= 1
        return (rows[0].used, rows[0].reserved) if rows else (0, 0)

    async def is_empty(self) -> bool:
        """Neither a session nor a reservation exists."""
        [row] = await self.query(
            "SELECT (SELECT count(*) FROM interview_sessions), (SELECT count(*) FROM usage_reservations),"
            " (SELECT coalesce(sum(reserved), 0) FROM usage_periods)"
        )
        return tuple(row) == (0, 0, 0)

    async def expire(self) -> int:
        """Run the task until it finds nothing and return the number of the expired sessions."""
        count = 0
        while await self.expire_one():
            count += 1
        return count

    async def report_start(self, session_id: str, started_at: datetime) -> None:
        """What step 5.4 does with the message about the first answer: the same locks in the same order."""
        async with self.unit_of_work() as uow:
            found = await uow.sessions.get(UUID(session_id))
            assert found is not None and found.user_id is not None
            await get_account(found.user_id, uow, for_update=True)
            session = await uow.sessions.get(found.id, for_update=True)
            assert session is not None
            active_id = await uow.sessions.get_active_id(session.workspace_id, found.user_id)
            session.start(started_at, has_other_active=active_id not in (None, session.id))
            await uow.sessions.save(session)
            await self.usage.settle(session.id, uow, started_at=started_at)

    async def report_finish(self, session_id: str, outcome: SessionOutcome) -> None:
        async with self.unit_of_work() as uow:
            session = await uow.sessions.get(UUID(session_id), for_update=True)
            assert session is not None
            session.finish(outcome, self.now)
            await uow.sessions.save(session)


@pytest_asyncio.fixture
async def interviews(
    settings: Settings,
    engine: AsyncEngine,
    models: FakeAiModels,
    session_factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[Interviews]:
    """The system templates are there already."""
    settings.internal_service_token = SecretStr(TOKEN)
    async with running_identity(settings, engine) as identity:
        interviews = Interviews(identity, settings, session_factory)
        await LoadCatalogue(interviews.unit_of_work, read_catalogue)()
        yield interviews
        await identity.query("TRUNCATE cv_file_deletions")
