from collections.abc import AsyncIterator, Callable
from typing import Any

import pytest
import pytest_asyncio
from ai_providers.testing import FakeAiModels
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from platform_core.config import Settings
from platform_core.training.adapters.catalogue_files import read_catalogue
from platform_core.training.adapters.unit_of_work import TrainingUnitOfWork
from platform_core.training.application.catalogue import LoadCatalogue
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
